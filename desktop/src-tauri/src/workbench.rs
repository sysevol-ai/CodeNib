//! Repositories as the person thinks of them: one repository, many checkouts.
//!
//! A repository is known by its origin (or, without one, by its first commit),
//! so every clone of it, on this Mac or on a host reached over SSH, and every
//! worktree of those clones, is listed under it. The Wiki is built once, on the
//! repository's Wiki source checkout; the other checkouts only show how they
//! differ from it.
//!
//! This module is plain `git` and `ssh` and knows nothing of the window, so it
//! is tested on its own. A checkout is named by a key: an absolute path on this
//! Mac (`/Users/me/code/x`), or `alias:/path` for a host from `~/.ssh/config`.

use std::collections::HashSet;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

/// The longest a diff sent to the Wiki may be; a larger change is summarised
/// by its file list.
pub const MAX_PATCH: usize = 4 * 1024 * 1024;
/// Where task and new worktrees go, under the home folder of their host.
pub const WORKTREE_ROOT: &str = "CodeNib/worktrees";
/// The branch prefix the task runner gives each change task.
pub const TASK_BRANCH: &str = "codenib/task-";

// ---- Where a checkout lives ------------------------------------------------

#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase", tag = "kind", content = "alias")]
pub enum Host {
    Local,
    Ssh(String),
}

impl Host {
    pub fn alias(&self) -> Option<&str> {
        match self {
            Host::Local => None,
            Host::Ssh(alias) => Some(alias),
        }
    }

    /// "This Mac", or the host's alias.
    pub fn label(&self) -> String {
        self.alias().unwrap_or("This Mac").to_owned()
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Location {
    pub host: Host,
    pub path: String,
}

impl Location {
    pub fn key(&self) -> String {
        key(&self.host, &self.path)
    }
}

/// A host alias as `~/.ssh/config` names one, safe to pass to `ssh`.
pub fn valid_alias(alias: &str) -> bool {
    !alias.is_empty()
        && !alias.starts_with('-')
        && alias.len() <= 128
        && alias
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-' | '@'))
}

/// `/abs/path` on this Mac, `alias:/abs/path` on a host.
pub fn parse_key(key: &str) -> Option<Location> {
    if key.starts_with('/') {
        return Some(Location {
            host: Host::Local,
            path: key.to_owned(),
        });
    }
    let (alias, path) = key.split_once(':')?;
    (valid_alias(alias) && path.starts_with('/')).then(|| Location {
        host: Host::Ssh(alias.to_owned()),
        path: path.to_owned(),
    })
}

/// A folder as a person types it: `~/code/x` is in their home.
pub fn typed_path(path: &str, home: &str) -> String {
    match path.strip_prefix("~/") {
        Some(rest) => format!("{}/{rest}", home.trim_end_matches('/')),
        None => path.to_owned(),
    }
}

/// Where a folder of this Mac really is. CodeNib refuses to index behind a
/// link a person can replace, so a project in `~/code`, a link to another
/// disk, did not open; the service is started on the folder itself.
pub fn real_folder(path: &Path) -> PathBuf {
    std::fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf())
}

/// Whether two keys name the same checkout. On this Mac the paths are
/// compared resolved: git lists `/private/var/...` for a folder saved as
/// `/var/...`, since `/var` is a link there.
pub fn same_checkout(a: &str, b: &str) -> bool {
    if a == b {
        return true;
    }
    match (parse_key(a), parse_key(b)) {
        (Some(x), Some(y)) if x.host == Host::Local && y.host == Host::Local => {
            match (
                std::fs::canonicalize(&x.path),
                std::fs::canonicalize(&y.path),
            ) {
                (Ok(p), Ok(q)) => p == q,
                _ => false,
            }
        }
        (Some(x), Some(y)) => {
            x.host == y.host && x.path.trim_end_matches('/') == y.path.trim_end_matches('/')
        }
        _ => false,
    }
}

pub fn key(host: &Host, path: &str) -> String {
    match host {
        Host::Local => path.to_owned(),
        Host::Ssh(alias) => format!("{alias}:{path}"),
    }
}

/// A word for a POSIX shell: single-quoted.
pub fn quote(word: &str) -> String {
    format!("'{}'", word.replace('\'', r"'\''"))
}

// ---- Running commands here or on a host -----------------------------------

/// What a finished command said.
#[derive(Debug)]
pub struct Ran {
    pub ok: bool,
    pub out: String,
    pub err: String,
}

/// Per-user install folders a host's login shell may leave off PATH.
pub const USER_PATH: &str = "PATH=\"$HOME/.local/bin:$HOME/.claude/local:$HOME/.npm-global/bin:$HOME/.bun/bin:$HOME/.cargo/bin:$HOME/bin:$PATH\"; export PATH; ";

/// Runs git (or anything) on this Mac or, over SSH, on a host.
///
/// SSH runs in batch mode, so it never asks for a password: it uses the
/// person's own `~/.ssh/config`, keys and agent. One master connection per
/// host is shared by every command (`ControlMaster`).
#[derive(Clone)]
pub struct Exec {
    /// PATH for commands on this Mac.
    pub search: String,
    /// Folder for SSH control sockets.
    pub control_dir: PathBuf,
    pub timeout: Duration,
    /// More `ssh` options, before every host (tests pass `-F <config>`).
    pub ssh_options: Vec<String>,
}

impl Exec {
    pub fn new(search: String, control_dir: PathBuf) -> Self {
        Exec {
            search,
            control_dir,
            timeout: Duration::from_secs(30),
            ssh_options: Vec::new(),
        }
    }

    /// `ssh` with the options every connection uses, up to the alias.
    pub fn ssh(&self, alias: &str) -> Command {
        self.prepare_control_dir();
        let mut command = Command::new("ssh");
        command
            .env("PATH", &self.search)
            .args(&self.ssh_options)
            .args([
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=10",
                "-o",
                "ServerAliveInterval=15",
                "-o",
                "ControlMaster=auto",
                "-o",
                &format!("ControlPath={}/%C", self.control_dir.display()),
                "-o",
                "ControlPersist=600",
                "--",
                alias,
            ]);
        command
    }

    /// `ssh -N -L` forwarding `local` on this Mac to `remote` on the host's
    /// loopback, on a connection of its own (not the shared master, whose
    /// lifetime is not this forward's).
    pub fn tunnel(&self, alias: &str, local: u16, remote: u16) -> Command {
        let mut command = Command::new("ssh");
        command
            .env("PATH", &self.search)
            .args(&self.ssh_options)
            .args([
                "-N",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=10",
                "-o",
                "ServerAliveInterval=15",
                "-o",
                "ServerAliveCountMax=3",
                "-o",
                "ExitOnForwardFailure=yes",
                "-o",
                "ControlMaster=no",
                "-o",
                "ControlPath=none",
                // What goes through is JSON and source: a tenth of its size.
                "-o",
                "Compression=yes",
                // A person waits for each answer. Without a terminal SSH would
                // mark it as bulk, which Wi-Fi sends after everything else.
                "-o",
                "IPQoS=af21",
                "-L",
                &format!("127.0.0.1:{local}:127.0.0.1:{remote}"),
                "--",
                alias,
            ]);
        command
    }

    fn prepare_control_dir(&self) {
        let _ = std::fs::create_dir_all(&self.control_dir);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ =
                std::fs::set_permissions(&self.control_dir, std::fs::Permissions::from_mode(0o700));
        }
    }

    /// A shell script run on the host in the person's login shell, so that
    /// tools installed in `~/.local/bin` and the like are found.
    pub fn remote_script(&self, alias: &str, script: &str) -> Command {
        let mut command = self.ssh(alias);
        // A login shell does not read ~/.bashrc, where per-user installs (the
        // Claude Code installer, uv, pipx, npm --prefix) usually put their
        // folder on PATH: add those folders, so `claude` and `codenib` are
        // found the way the person's own terminal finds them.
        let script = format!("{USER_PATH}{script}");
        let wrapper = format!(
            "if [ -n \"$SHELL\" ] && [ -x \"$SHELL\" ]; then exec \"$SHELL\" -lc {s}; else exec sh -c {s}; fi",
            s = quote(&script)
        );
        command.arg(format!("sh -c {}", quote(&wrapper)));
        command
    }

    /// The command that runs `program args` in `cwd` on `host`.
    pub fn command(&self, host: &Host, cwd: Option<&str>, program: &str, args: &[&str]) -> Command {
        match host {
            Host::Local => {
                let mut command = Command::new(program);
                command.args(args).env("PATH", &self.search);
                if let Some(cwd) = cwd {
                    command.current_dir(cwd);
                }
                command
            }
            Host::Ssh(alias) => {
                let mut script = String::new();
                if let Some(cwd) = cwd {
                    script.push_str(&format!("cd {} && ", quote(cwd)));
                }
                script.push_str("exec ");
                script.push_str(&quote(program));
                for arg in args {
                    script.push(' ');
                    script.push_str(&quote(arg));
                }
                self.remote_script(alias, &script)
            }
        }
    }

    pub fn run(
        &self,
        host: &Host,
        cwd: Option<&str>,
        program: &str,
        args: &[&str],
    ) -> Result<Ran, String> {
        finish(self.command(host, cwd, program, args), self.timeout)
    }

    /// stdout of a command that must succeed.
    pub fn output(
        &self,
        host: &Host,
        cwd: Option<&str>,
        program: &str,
        args: &[&str],
    ) -> Result<String, String> {
        let ran = self.run(host, cwd, program, args)?;
        if ran.ok {
            Ok(ran.out)
        } else {
            Err(first_line(&ran.err).unwrap_or_else(|| format!("{program} failed")))
        }
    }

    pub fn git(&self, host: &Host, cwd: &str, args: &[&str]) -> Result<String, String> {
        let mut all = vec!["-c", "color.ui=false", "-c", "core.quotepath=false"];
        all.extend_from_slice(args);
        self.output(host, Some(cwd), "git", &all)
    }
}

fn first_line(text: &str) -> Option<String> {
    text.lines()
        .map(str::trim)
        .find(|line| !line.is_empty())
        .map(str::to_owned)
}

/// Run a command to its end within `limit`, reading both streams as it goes.
pub fn finish(command: Command, limit: Duration) -> Result<Ran, String> {
    finish_with_input(command, limit, Stdio::null())
}

/// [`finish`], with `input` as the command's stdin (a file sent to a host).
pub fn finish_with_input(
    mut command: Command,
    limit: Duration,
    input: Stdio,
) -> Result<Ran, String> {
    let mut child = command
        .stdin(input)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|error| format!("could not run {:?}: {error}", command.get_program()))?;
    let mut stdout = child.stdout.take();
    let mut stderr = child.stderr.take();
    let reader = thread::spawn(move || {
        let mut out = Vec::new();
        if let Some(stream) = stdout.as_mut() {
            let _ = stream.read_to_end(&mut out);
        }
        out
    });
    let err_reader = thread::spawn(move || {
        let mut err = Vec::new();
        if let Some(stream) = stderr.as_mut() {
            let _ = stream.read_to_end(&mut err);
        }
        err
    });
    let deadline = Instant::now() + limit;
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(20)),
            Ok(None) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!(
                    "{:?} took longer than {}s",
                    command.get_program(),
                    limit.as_secs()
                ));
            }
            Err(error) => return Err(error.to_string()),
        }
    };
    let out = reader.join().unwrap_or_default();
    let err = err_reader.join().unwrap_or_default();
    Ok(Ran {
        ok: status.success(),
        out: String::from_utf8_lossy(&out).into_owned(),
        err: String::from_utf8_lossy(&err).into_owned(),
    })
}

// ---- Which repository a checkout belongs to ---------------------------------

/// A remote address reduced to `host/owner/repo`, lower case: the same for
/// the https and ssh spellings of one repository.
pub fn normalize_remote(url: &str) -> Option<String> {
    let url = url.trim();
    if url.is_empty() {
        return None;
    }
    let (host, path) = if let Some((scheme, rest)) = url.split_once("://") {
        if scheme == "file" {
            return Some(format!(
                "file:{}",
                rest.trim_end_matches('/').trim_end_matches(".git")
            ));
        }
        let (authority, path) = rest.split_once('/')?;
        let host = authority.rsplit('@').next()?;
        let host = host.split(':').next()?;
        (host.to_owned(), path.to_owned())
    } else if url.starts_with('/') || url.starts_with('.') {
        return Some(format!(
            "file:{}",
            url.trim_end_matches('/').trim_end_matches(".git")
        ));
    } else {
        // scp-like: [user@]host:owner/repo
        let (authority, path) = url.split_once(':')?;
        let host = authority.rsplit('@').next()?;
        (host.to_owned(), path.to_owned())
    };
    let path = path.trim_matches('/');
    let path = path
        .strip_suffix(".git")
        .unwrap_or(path)
        .trim_end_matches('/');
    if host.is_empty() || path.is_empty() || path.split('/').any(|p| p.is_empty() || p == "..") {
        return None;
    }
    Some(format!(
        "{}/{}",
        host.to_ascii_lowercase(),
        path.to_ascii_lowercase()
    ))
}

/// `owner/repo` when the identity is a GitHub repository.
pub fn github_slug(identity: &str) -> Option<String> {
    let rest = identity.strip_prefix("github.com/")?;
    let mut parts = rest.split('/');
    let (owner, repo) = (parts.next()?, parts.next()?);
    parts.next().is_none().then(|| format!("{owner}/{repo}"))
}

/// The repository a checkout belongs to: its origin, else its first commit,
/// else the checkout itself.
pub fn identity(exec: &Exec, location: &Location) -> String {
    if let Ok(url) = exec.git(
        &location.host,
        &location.path,
        &["config", "--get", "remote.origin.url"],
    ) {
        if let Some(id) = normalize_remote(&url) {
            return id;
        }
    }
    if let Ok(roots) = exec.git(
        &location.host,
        &location.path,
        &["rev-list", "--max-parents=0", "HEAD"],
    ) {
        let mut roots: Vec<&str> = roots.split_whitespace().collect();
        roots.sort_unstable();
        if let Some(first) = roots.first() {
            return format!("root:{first}");
        }
    }
    format!("path:{}", location.key())
}

/// The top of the working tree a folder is in.
pub fn toplevel(exec: &Exec, location: &Location) -> Result<String, String> {
    exec.git(
        &location.host,
        &location.path,
        &["rev-parse", "--show-toplevel"],
    )
    .map(|text| text.trim().to_owned())
    .and_then(|top| {
        if top.is_empty() {
            Err("not a git repository".to_owned())
        } else {
            Ok(top)
        }
    })
}

// ---- Worktrees -------------------------------------------------------------

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Worktree {
    pub path: String,
    pub head: String,
    /// The branch, without `refs/heads/`; none when detached.
    pub branch: Option<String>,
    pub bare: bool,
    pub locked: bool,
    pub prunable: bool,
}

/// Read `git worktree list --porcelain`.
pub fn parse_worktrees(text: &str) -> Vec<Worktree> {
    let mut found = Vec::new();
    let mut current: Option<Worktree> = None;
    for line in text.lines().chain(std::iter::once("")) {
        if line.is_empty() {
            if let Some(done) = current.take() {
                found.push(done);
            }
            continue;
        }
        let (word, rest) = line.split_once(' ').unwrap_or((line, ""));
        match word {
            "worktree" => {
                if let Some(done) = current.take() {
                    found.push(done);
                }
                current = Some(Worktree {
                    path: rest.to_owned(),
                    head: String::new(),
                    branch: None,
                    bare: false,
                    locked: false,
                    prunable: false,
                });
            }
            _ => {
                let Some(tree) = current.as_mut() else {
                    continue;
                };
                match word {
                    "HEAD" => tree.head = rest.to_owned(),
                    "branch" => {
                        tree.branch =
                            Some(rest.strip_prefix("refs/heads/").unwrap_or(rest).to_owned())
                    }
                    "bare" => tree.bare = true,
                    "locked" => tree.locked = true,
                    "prunable" => tree.prunable = true,
                    _ => {}
                }
            }
        }
    }
    found
}

pub fn worktrees(exec: &Exec, location: &Location) -> Result<Vec<Worktree>, String> {
    exec.git(
        &location.host,
        &location.path,
        &["worktree", "list", "--porcelain"],
    )
    .map(|text| parse_worktrees(&text))
}

/// The task a worktree's branch belongs to: `codenib/task-01j…` → `01J…`.
pub fn task_of(branch: Option<&str>) -> Option<String> {
    let id = branch?.strip_prefix(TASK_BRANCH)?;
    (!id.is_empty() && id.chars().all(|c| c.is_ascii_alphanumeric()))
        .then(|| id.to_ascii_uppercase())
}

/// Files with uncommitted changes, untracked ones included.
pub fn dirty_count(exec: &Exec, host: &Host, path: &str) -> Result<usize, String> {
    exec.git(
        host,
        path,
        &["status", "--porcelain=v1", "--untracked-files=normal"],
    )
    .map(|text| text.lines().filter(|line| !line.trim().is_empty()).count())
}

/// A folder name for a branch: `feat/ssh hosts` → `feat-ssh-hosts`.
pub fn branch_folder(branch: &str) -> String {
    let mut out = String::new();
    for c in branch.chars() {
        if c.is_ascii_alphanumeric() || c == '.' || c == '_' {
            out.push(c);
        } else if !out.ends_with('-') {
            out.push('-');
        }
    }
    let trimmed = out.trim_matches(|c| c == '-' || c == '.').to_owned();
    if trimmed.is_empty() {
        "worktree".to_owned()
    } else {
        trimmed
    }
}

/// A branch name git accepts, checked before it reaches git.
pub fn valid_branch(branch: &str) -> bool {
    !branch.is_empty()
        && branch.len() <= 200
        && !branch.starts_with('-')
        && !branch.starts_with('/')
        && !branch.ends_with('/')
        && !branch.ends_with(".lock")
        && !branch.contains("..")
        && !branch.contains("//")
        && !branch.contains("@{")
        && branch
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '/' | '-' | '_' | '.'))
}

/// The home folder on a host.
pub fn home(exec: &Exec, host: &Host) -> Result<String, String> {
    match host {
        Host::Local => std::env::var("HOME").map_err(|_| "HOME is not set".to_owned()),
        Host::Ssh(alias) => finish(
            exec.remote_script(alias, "printf %s \"$HOME\""),
            exec.timeout,
        )
        .and_then(|ran| {
            let home = ran.out.trim().to_owned();
            if ran.ok && home.starts_with('/') {
                Ok(home)
            } else {
                Err(first_line(&ran.err)
                    .unwrap_or_else(|| "could not read the host's home folder".to_owned()))
            }
        }),
    }
}

// ---- Folders on a host, for the folder field ---------------------------------

/// A folder that completes what was typed.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Folder {
    pub path: String,
    /// A git checkout: a folder with `.git` in it.
    pub git: bool,
}

/// What the folder field shows under what was typed.
#[derive(Debug, Default, PartialEq, Serialize)]
pub struct Folders {
    /// The home folder on the host.
    pub home: String,
    /// The folder whose subfolders are listed, ending in `/`.
    pub base: String,
    pub folders: Vec<Folder>,
    /// More folders matched than are listed.
    pub more: bool,
}

const FOLDERS_MARK: &str = "@@codenib-folders";
/// The most folders listed for one prefix.
pub const MAX_FOLDERS: usize = 200;

/// A POSIX shell script that lists the folders completing `typed`: the
/// subfolders of its parent whose names start with its last part. Empty or
/// `~` means the home folder; a relative path is taken from home. Hidden
/// folders are listed only once a `.` is typed.
pub fn folders_script(typed: &str) -> String {
    format!(
        r#"t={typed}
case "$t" in
  ''|'~') t="$HOME/" ;;
  '~/'*) t="$HOME/${{t#??}}" ;;
  /*) ;;
  *) t="$HOME/$t" ;;
esac
dir="${{t%/*}}/"
part="${{t##*/}}"
printf '%s
' '{mark}'
printf 'home	%s
' "$HOME"
printf 'base	%s
' "$dir"
n=0
for d in "$dir$part"*/; do
  [ -d "$d" ] || continue
  case "$d" in */./|*/../) continue ;; esac
  n=$((n + 1))
  if [ "$n" -gt {max} ]; then printf 'more
'; break; fi
  d="${{d%/}}"
  if [ -e "$d/.git" ]; then printf 'git	%s
' "$d"; else printf 'dir	%s
' "$d"; fi
done
"#,
        typed = quote(typed),
        mark = FOLDERS_MARK,
        max = MAX_FOLDERS,
    )
}

/// What [`folders_script`] printed; None when it did not run.
pub fn parse_folders(out: &str) -> Option<Folders> {
    let mut lines = out.lines().skip_while(|line| *line != FOLDERS_MARK);
    lines.next()?;
    let mut found = Folders::default();
    for line in lines {
        match line.split_once('\t') {
            Some(("home", home)) => found.home = home.to_owned(),
            Some(("base", base)) => found.base = base.to_owned(),
            Some(("git", path)) => found.folders.push(Folder {
                path: path.to_owned(),
                git: true,
            }),
            Some(("dir", path)) => found.folders.push(Folder {
                path: path.to_owned(),
                git: false,
            }),
            _ if line == "more" => found.more = true,
            _ => {}
        }
    }
    Some(found)
}

/// The folders on a host that complete `typed`. Runs `sh` directly rather
/// than the login shell: zsh stops at a glob that matches nothing, and a
/// profile may print.
pub fn host_folders(exec: &Exec, alias: &str, typed: &str) -> Result<Folders, String> {
    let mut command = exec.ssh(alias);
    command.arg(format!("sh -c {}", quote(&folders_script(typed))));
    let ran = finish(command, exec.timeout)?;
    parse_folders(&ran.out).ok_or_else(|| {
        first_line(&ran.err).unwrap_or_else(|| "could not list the host's folders".to_owned())
    })
}

/// Where a new worktree goes: `~/CodeNib/worktrees/<owner>/<repo>/<branch>`.
pub fn worktree_destination(home: &str, repo_name: &str, branch: &str) -> String {
    let repo: Vec<String> = repo_name
        .split('/')
        .filter(|p| !p.is_empty() && *p != "..")
        .map(branch_folder)
        .collect();
    let repo = if repo.is_empty() {
        "repository".to_owned()
    } else {
        repo.join("/")
    };
    format!(
        "{}/{WORKTREE_ROOT}/{repo}/{}",
        home.trim_end_matches('/'),
        branch_folder(branch)
    )
}

/// Make a worktree on a new branch (from `base`) or on an existing branch.
pub fn add_worktree(
    exec: &Exec,
    clone: &Location,
    destination: &str,
    branch: &str,
    base: Option<&str>,
) -> Result<(), String> {
    if !valid_branch(branch) {
        return Err(format!("{branch} is not a branch name git accepts"));
    }
    if let Some(parent) = Path::new(destination).parent() {
        let parent = parent.display().to_string();
        exec.output(&clone.host, None, "mkdir", &["-p", "--", &parent])?;
    }
    let exists = exec
        .git(
            &clone.host,
            &clone.path,
            &[
                "rev-parse",
                "--verify",
                "--quiet",
                &format!("refs/heads/{branch}"),
            ],
        )
        .is_ok();
    if exists {
        exec.git(
            &clone.host,
            &clone.path,
            &["worktree", "add", "--", destination, branch],
        )?;
    } else {
        let mut args = vec!["worktree", "add", "-b", branch, "--", destination];
        if let Some(base) = base {
            args.push(base);
        }
        exec.git(&clone.host, &clone.path, &args)?;
    }
    Ok(())
}

/// Remove a worktree that is not the clone's own; the branch stays.
pub fn remove_worktree(
    exec: &Exec,
    clone: &Location,
    worktree: &str,
    force: bool,
) -> Result<(), String> {
    if worktree.trim_end_matches('/') == clone.path.trim_end_matches('/') {
        return Err("a clone's own checkout is not a worktree to remove".to_owned());
    }
    let mut args = vec!["worktree", "remove"];
    if force {
        args.push("--force");
    }
    args.extend(["--", worktree]);
    exec.git(&clone.host, &clone.path, &args)?;
    let _ = exec.git(&clone.host, &clone.path, &["worktree", "prune"]);
    Ok(())
}

/// Copy the notes, tasks and page edits of one checkout's `.codenib/` into
/// another's on the same host, never over a file already there: the Wiki
/// moving to another checkout takes its notes along.
pub fn carry_notes(exec: &Exec, host: &Host, from: &str, to: &str) -> Result<(), String> {
    // File by file rather than `cp -Rn`: macOS's cp exits 1 whenever -n
    // skips a file, and skipping files already there is the point here.
    let script = format!(
        "f={f}/.codenib; t={t}/.codenib; [ -d \"$f\" ] || exit 0; \
mkdir -p \"$t\" && cd \"$f\" || exit 1; \
find . -type f | while IFS= read -r p; do \
[ -e \"$t/$p\" ] && continue; \
mkdir -p \"$t/$(dirname \"$p\")\" && cp -p \"$p\" \"$t/$p\" || exit 1; \
done",
        f = quote(from.trim_end_matches('/')),
        t = quote(to.trim_end_matches('/')),
    );
    exec.output(host, None, "sh", &["-c", &script]).map(|_| ())
}

// ---- How a checkout differs from the Wiki ----------------------------------

/// What a checkout changed relative to the commit the Wiki was built from.
#[derive(Clone, Debug, Default, Serialize)]
pub struct Changes {
    /// The Wiki's commit is not in this clone: fetch first.
    pub need_fetch: bool,
    pub merge_base: String,
    /// `git diff -U0` from the merge base to the working tree; empty when
    /// there is nothing, or when it was too large to send (`truncated`).
    pub patch: String,
    pub truncated: bool,
    /// Every file the checkout changed, untracked ones included.
    pub files: Vec<String>,
    /// Files the Wiki's branch also changed since the merge base: their line
    /// numbers no longer match the Wiki's, so they match by file only.
    pub moved: Vec<String>,
}

pub fn changes(exec: &Exec, host: &Host, path: &str, base: &str) -> Result<Changes, String> {
    if base.is_empty() || !base.chars().all(|c| c.is_ascii_hexdigit()) {
        return Err("the Wiki's commit is unknown".to_owned());
    }
    let commit = format!("{base}^{{commit}}");
    if exec
        .git(host, path, &["rev-parse", "--verify", "--quiet", &commit])
        .is_err()
    {
        return Ok(Changes {
            need_fetch: true,
            ..Changes::default()
        });
    }
    let merge_base = exec
        .git(host, path, &["merge-base", base, "HEAD"])?
        .trim()
        .to_owned();
    let mut patch = exec.git(
        host,
        path,
        &[
            "diff",
            "-U0",
            "--no-ext-diff",
            "--no-renames",
            "--no-textconv",
            &merge_base,
            "--",
            ".",
        ],
    )?;
    let mut truncated = false;
    if patch.len() > MAX_PATCH {
        patch.clear();
        truncated = true;
    }
    let mut files: Vec<String> = exec
        .git(
            host,
            path,
            &[
                "diff",
                "--name-only",
                "--no-renames",
                &merge_base,
                "--",
                ".",
            ],
        )?
        .lines()
        .map(str::to_owned)
        .collect();
    let untracked = exec.git(host, path, &["ls-files", "--others", "--exclude-standard"])?;
    let mut seen: HashSet<String> = files.iter().cloned().collect();
    for file in untracked.lines() {
        if !file.starts_with(".codenib/") && seen.insert(file.to_owned()) {
            files.push(file.to_owned());
        }
    }
    files.retain(|file| !file.starts_with(".codenib/"));
    let moved = if merge_base.starts_with(base) || base.starts_with(&merge_base) {
        Vec::new()
    } else {
        let on_main: HashSet<String> = exec
            .git(
                host,
                path,
                &["diff", "--name-only", "--no-renames", &merge_base, base],
            )?
            .lines()
            .map(str::to_owned)
            .collect();
        files
            .iter()
            .filter(|f| on_main.contains(*f))
            .cloned()
            .collect()
    };
    Ok(Changes {
        need_fetch: false,
        merge_base,
        patch,
        truncated,
        files,
        moved,
    })
}

// ---- Hosts ------------------------------------------------------------------

/// The concrete host aliases a `~/.ssh/config` names (no patterns).
pub fn parse_ssh_hosts(text: &str) -> (Vec<String>, Vec<String>) {
    let mut hosts = Vec::new();
    let mut includes = Vec::new();
    for raw in text.lines() {
        let line = raw.split('#').next().unwrap_or("").trim();
        if line.is_empty() {
            continue;
        }
        let (word, rest) = match line.find(|c: char| c.is_whitespace() || c == '=') {
            Some(at) => (
                &line[..at],
                line[at..].trim_start_matches(|c: char| c.is_whitespace() || c == '='),
            ),
            None => (line, ""),
        };
        match word.to_ascii_lowercase().as_str() {
            "host" => {
                for alias in rest.split_whitespace() {
                    let alias = alias.trim_matches('"');
                    if valid_alias(alias) && !alias.contains(['*', '?', '!']) {
                        hosts.push(alias.to_owned());
                    }
                }
            }
            "include" => includes.extend(
                rest.split_whitespace()
                    .map(|s| s.trim_matches('"').to_owned()),
            ),
            _ => {}
        }
    }
    (hosts, includes)
}

/// Every concrete alias in `~/.ssh/config` and the files it includes.
pub fn ssh_hosts(home: &Path) -> Vec<String> {
    let ssh_dir = home.join(".ssh");
    let mut seen = HashSet::new();
    let mut found = Vec::new();
    let mut queue = vec![(ssh_dir.join("config"), 0usize)];
    let mut visited = HashSet::new();
    while let Some((file, depth)) = queue.pop() {
        if depth > 4 || !visited.insert(file.clone()) {
            continue;
        }
        let Ok(text) = std::fs::read_to_string(&file) else {
            continue;
        };
        let (hosts, includes) = parse_ssh_hosts(&text);
        for alias in hosts {
            if seen.insert(alias.clone()) {
                found.push(alias);
            }
        }
        for include in includes {
            let pattern = if let Some(rest) = include.strip_prefix("~/") {
                home.join(rest)
            } else if include.starts_with('/') {
                PathBuf::from(&include)
            } else {
                ssh_dir.join(&include)
            };
            for path in expand_star(&pattern) {
                queue.push((path, depth + 1));
            }
        }
    }
    found
}

/// A path whose last part may hold `*`.
fn expand_star(pattern: &Path) -> Vec<PathBuf> {
    let name = pattern
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default();
    if !name.contains('*') {
        return vec![pattern.to_path_buf()];
    }
    let Some(folder) = pattern.parent() else {
        return Vec::new();
    };
    let (prefix, suffix) = name.split_once('*').unwrap_or((&name, ""));
    let mut found: Vec<PathBuf> = std::fs::read_dir(folder)
        .map(|entries| {
            entries
                .filter_map(Result::ok)
                .map(|entry| entry.path())
                .filter(|path| {
                    let n = path
                        .file_name()
                        .map(|n| n.to_string_lossy().into_owned())
                        .unwrap_or_default();
                    n.starts_with(prefix) && n.ends_with(suffix) && path.is_file()
                })
                .collect()
        })
        .unwrap_or_default();
    found.sort();
    found
}

// ---- herdr -------------------------------------------------------------------

/// A Terminal line that opens a checkout in herdr (herdr.dev): a workspace
/// rooted at it, labelled, focused. When no herdr server runs yet, one is
/// started first; either way the line ends attached to herdr, and if the
/// workspace could not be made herdr still opens.
pub fn herdr_line(host: &Host, path: &str, label: &str) -> String {
    let create = format!(
        "herdr workspace create --cwd {} --label {} --focus",
        quote(path),
        quote(label)
    );
    match host {
        Host::Local => format!(
            "{create} >/dev/null 2>&1 || {{ (herdr server >/dev/null 2>&1 &); sleep 1; {create} >/dev/null 2>&1; }}; exec herdr"
        ),
        Host::Ssh(alias) => {
            let remote = format!(
                "{create} >/dev/null 2>&1 || {{ (nohup herdr server >/dev/null 2>&1 &); sleep 1; {create} >/dev/null 2>&1; }}; true"
            );
            format!(
                "ssh {a} {r}; exec herdr --remote {a}",
                a = quote(alias),
                r = quote(&format!("exec \"$SHELL\" -lc {}", quote(&remote)))
            )
        }
    }
}

// ---- CodeNib running on a host ----------------------------------------------

/// The line `codenib wiki` prints with its API address (`--api-port 0`).
pub const API_LINE: &str = "CodeNib API is ready: ";

/// The folder on a host that keeps one Wiki service's pid and log.
pub fn service_dir(path: &str) -> String {
    use std::hash::{Hash, Hasher};
    let mut hasher = std::collections::hash_map::DefaultHasher::new();
    path.hash(&mut hasher);
    format!("$HOME/.codenib/app/{:016x}", hasher.finish())
}

/// Start `codenib wiki` on a host, detached from the SSH session so it keeps
/// running when this Mac sleeps, unless it already runs. Prints `running` or
/// `started`.
///
/// `pwd -P` names the folder without the links on the way to it, which
/// CodeNib refuses to index behind.
///
/// Pages are written when the person asks (`CODENIB_WIKI_PREWARM=0`); the
/// Wiki's "write all pages" switch writes the rest (see `page_writer`).
pub fn start_script(program: &str, path: &str, extra: &[String]) -> String {
    let dir = service_dir(path);
    let mut args = String::new();
    for arg in extra {
        args.push(' ');
        args.push_str(&quote(arg));
    }
    format!(
        "d=\"{dir}\"; mkdir -p \"$d\" && chmod 700 \"$d\" || exit 3; \
if [ -f \"$d/pid\" ] && kill -0 \"$(cat \"$d/pid\")\" 2>/dev/null; then echo running; exit 0; fi; \
cd {q} || exit 4; \
if command -v setsid >/dev/null 2>&1; then s=setsid; else s=; fi; \
nohup $s env CODENIB_WIKI_PREWARM=0 CODENIB_WIKI_OPEN_FIRST=1 {program} wiki \"$(pwd -P)\" --no-open --port 0 --api-port 0{args} >\"$d/log\" 2>&1 </dev/null & \
echo $! >\"$d/pid\"; echo started",
        q = quote(path),
        program = program,
    )
}

/// Print whether the service runs, its ready lines and the last of its log.
///
/// The ready lines come from the whole log: a service that has run for a
/// while has logged so many requests that they are long out of the tail, and
/// an app that comes back to it must still find its address.
pub fn status_script(path: &str) -> String {
    let dir = service_dir(path);
    format!(
        "d=\"{dir}\"; if [ -f \"$d/pid\" ] && kill -0 \"$(cat \"$d/pid\")\" 2>/dev/null; then echo '#running'; else echo '#stopped'; fi; \
if [ -f \"$d/log\" ]; then grep -a -F {api} \"$d/log\" | tail -n 1; grep -a -F {ready} \"$d/log\" | tail -n 1; tail -n 400 \"$d/log\"; fi; true",
        api = quote(API_LINE),
        ready = quote(crate::READY),
    )
}

/// Stop the service and everything it started.
pub fn stop_script(path: &str) -> String {
    let dir = service_dir(path);
    format!(
        "d=\"{dir}\"; if [ -f \"$d/pid\" ]; then p=\"$(cat \"$d/pid\")\"; \
kill -INT -- -\"$p\" 2>/dev/null || kill -INT \"$p\" 2>/dev/null; \
i=0; while kill -0 \"$p\" 2>/dev/null && [ $i -lt 40 ]; do sleep 0.2; i=$((i+1)); done; \
kill -KILL -- -\"$p\" 2>/dev/null || kill -KILL \"$p\" 2>/dev/null; rm -f \"$d/pid\"; fi; true"
    )
}

/// The service as its status output describes it.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct RemoteService {
    pub running: bool,
    /// The ready address with its session key.
    pub ready: Option<String>,
    pub api_port: Option<u16>,
    /// The last lines, to explain a failure.
    pub tail: Vec<String>,
}

pub fn parse_status(text: &str, ready_marker: &str) -> RemoteService {
    let mut service = RemoteService::default();
    for line in text.lines() {
        let line = line.trim_end();
        if line == "#running" {
            service.running = true;
            continue;
        }
        if line == "#stopped" {
            continue;
        }
        if let Some(at) = line.find(ready_marker) {
            service.ready = Some(line[at + ready_marker.len()..].trim().to_owned());
        }
        if let Some(at) = line.find(API_LINE) {
            service.api_port = line[at + API_LINE.len()..]
                .trim()
                .rsplit(':')
                .next()
                .and_then(|port| port.trim_end_matches('/').parse().ok());
        }
        if !line.is_empty() {
            service.tail.push(line.to_owned());
        }
    }
    let excess = service.tail.len().saturating_sub(12);
    service.tail.drain(..excess);
    service
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_long_running_service_is_found_again() {
        let home = temp_dir("status-home");
        let path = "/srv/repo";
        let dir = home.join(".codenib/app").join(
            service_dir(path)
                .rsplit('/')
                .next()
                .expect("a folder name")
                .to_owned(),
        );
        std::fs::create_dir_all(&dir).expect("service folder");
        let mut log = String::from(
            "CodeNib API is ready: http://127.0.0.1:35665\n\
             CodeNib Wiki is ready: http://127.0.0.1:43095/repo?session=KEY\n",
        );
        for n in 0..1000 {
            log.push_str(&format!(
                "INFO: 127.0.0.1:{n} - \"GET /api/repos HTTP/1.1\" 200 OK\n"
            ));
        }
        std::fs::write(dir.join("log"), log).expect("log");
        std::fs::write(dir.join("pid"), std::process::id().to_string()).expect("pid");

        let out = std::process::Command::new("sh")
            .arg("-c")
            .arg(status_script(path))
            .env("HOME", &home)
            .output()
            .expect("sh runs");
        let service = parse_status(&String::from_utf8_lossy(&out.stdout), crate::READY);

        assert!(service.running);
        assert_eq!(service.api_port, Some(35665));
        assert_eq!(
            service.ready.as_deref(),
            Some("http://127.0.0.1:43095/repo?session=KEY")
        );
        let _ = std::fs::remove_dir_all(&home);
    }

    /// As over ssh: the login shell (`LOGIN_SHELL`, else sh) parses the
    /// command line once before sh runs the script.
    fn list(home: &Path, typed: &str) -> Folders {
        let login = std::env::var("LOGIN_SHELL").unwrap_or_else(|_| "sh".to_owned());
        let out = Command::new(login)
            .arg("-c")
            .arg(format!("sh -c {}", quote(&folders_script(typed))))
            .env("HOME", home)
            .output()
            .unwrap();
        parse_folders(&String::from_utf8_lossy(&out.stdout)).unwrap()
    }

    fn names(found: &Folders) -> Vec<(String, bool)> {
        found
            .folders
            .iter()
            .map(|f| {
                let name = f.path.rsplit('/').next().unwrap_or_default().to_owned();
                (name, f.git)
            })
            .collect()
    }

    #[test]
    fn folders_complete_what_was_typed_from_home() {
        let home = temp_dir("folders");
        std::fs::create_dir_all(home.join("code/shop/.git")).unwrap();
        std::fs::create_dir_all(home.join("code/notes")).unwrap();
        std::fs::create_dir_all(home.join(".config")).unwrap();
        std::fs::create_dir_all(home.join("it's here")).unwrap();
        std::fs::write(home.join("code.txt"), "").unwrap();
        let h = home.to_string_lossy().into_owned();

        let start = list(&home, "");
        assert_eq!(start.home, h);
        assert_eq!(start.base, format!("{h}/"));
        // Not the file, and not hidden folders until a dot is typed.
        assert_eq!(
            names(&start),
            [("code".to_owned(), false), ("it's here".to_owned(), false)]
        );
        assert_eq!(names(&list(&home, "~/co")), [("code".to_owned(), false)]);
        assert_eq!(names(&list(&home, "co")), [("code".to_owned(), false)]);
        assert_eq!(names(&list(&home, "~/.")), [(".config".to_owned(), false)]);
        let inside = list(&home, &format!("{h}/code/"));
        assert_eq!(inside.base, format!("{h}/code/"));
        assert_eq!(
            names(&inside),
            [("notes".to_owned(), false), ("shop".to_owned(), true)]
        );
        assert_eq!(inside.folders[1].path, format!("{h}/code/shop"));
        assert_eq!(
            names(&list(&home, &format!("{h}/code/s"))),
            [("shop".to_owned(), true)]
        );
        // Typed text is a literal prefix, never a pattern or a command.
        assert_eq!(
            names(&list(&home, "it's")),
            [("it's here".to_owned(), false)]
        );
        assert!(list(&home, "*").folders.is_empty());
        assert!(list(&home, "$(touch pwned)").folders.is_empty());
        assert!(!home.join("pwned").exists());
        assert!(list(&home, "/no/such/folder/").folders.is_empty());
        let _ = std::fs::remove_dir_all(&home);
    }

    #[test]
    fn folders_skip_what_a_login_shell_printed_first() {
        let out = "Welcome!\n@@codenib-folders\nhome\t/home/me\nbase\t/home/me/\ngit\t/home/me/shop\nmore\n";
        let found = parse_folders(out).unwrap();
        assert_eq!(found.home, "/home/me");
        assert_eq!(
            found.folders,
            [Folder {
                path: "/home/me/shop".to_owned(),
                git: true
            }]
        );
        assert!(found.more);
        assert!(parse_folders("Permission denied (publickey).").is_none());
    }

    fn temp_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "codenib-workbench-{name}-{}-{}",
            std::process::id(),
            Instant::now().elapsed().as_nanos()
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn exec() -> Exec {
        Exec::new(
            std::env::var("PATH").unwrap_or_default(),
            std::env::temp_dir().join("codenib-ssh-test"),
        )
    }

    fn sh(dir: &Path, script: &str) {
        let status = Command::new("sh")
            .arg("-c")
            .arg(script)
            .current_dir(dir)
            .env("GIT_AUTHOR_NAME", "t")
            .env("GIT_AUTHOR_EMAIL", "t@example.invalid")
            .env("GIT_COMMITTER_NAME", "t")
            .env("GIT_COMMITTER_EMAIL", "t@example.invalid")
            .env("GIT_CONFIG_NOSYSTEM", "1")
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .status()
            .unwrap();
        assert!(status.success(), "{script}");
    }

    fn repo(name: &str) -> PathBuf {
        let dir = temp_dir(name);
        sh(
            &dir,
            "git init -q -b main . && printf 'a\\nb\\nc\\nd\\n' > x.py && printf 'one\\n' > y.py && git add . && git commit -qm first",
        );
        dir
    }

    fn local(path: &Path) -> Location {
        Location {
            host: Host::Local,
            path: path.display().to_string(),
        }
    }

    #[test]
    fn a_typed_path_may_start_at_the_home_folder() {
        assert_eq!(typed_path("~/code/x", "/Users/me"), "/Users/me/code/x");
        assert_eq!(typed_path("/srv/~/x", "/Users/me"), "/srv/~/x");
        assert_eq!(typed_path("box:/home/me/x", "/Users/me"), "box:/home/me/x");
    }

    #[test]
    fn keys_name_this_mac_or_a_host() {
        assert_eq!(parse_key("/Users/me/x").unwrap().host, Host::Local);
        let remote = parse_key("gpu-box:/home/me/x").unwrap();
        assert_eq!(remote.host, Host::Ssh("gpu-box".into()));
        assert_eq!(remote.path, "/home/me/x");
        assert_eq!(remote.key(), "gpu-box:/home/me/x");
        assert!(parse_key("relative/path").is_none());
        assert!(parse_key("-oProxyCommand=x:/tmp").is_none());
        assert!(parse_key("box:relative").is_none());
        assert!(!valid_alias("a b"));
        assert!(valid_alias("me@box.example"));
    }

    #[test]
    fn a_linked_folder_is_the_same_checkout() {
        let real = temp_dir("same-real");
        let link = real.parent().unwrap().join(format!(
            "{}-link",
            real.file_name().unwrap().to_string_lossy()
        ));
        let _ = std::fs::remove_file(&link);
        std::os::unix::fs::symlink(&real, &link).unwrap();
        let (r, l) = (real.display().to_string(), link.display().to_string());
        assert!(same_checkout(&l, &r));
        assert_eq!(real_folder(&link), std::fs::canonicalize(&real).unwrap());
        assert_eq!(real_folder(Path::new("/no/such")), Path::new("/no/such"));
        assert!(same_checkout(&format!("{r}/"), &r));
        assert!(!same_checkout(&r, "/elsewhere"));
        assert!(same_checkout("box:/srv/x/", "box:/srv/x"));
        assert!(!same_checkout("box:/srv/x", "other:/srv/x"));
        let _ = std::fs::remove_file(&link);
        let _ = std::fs::remove_dir_all(&real);
    }

    #[test]
    fn quotes_for_a_posix_shell() {
        assert_eq!(quote("a b"), "'a b'");
        assert_eq!(quote("it's"), r"'it'\''s'");
    }

    #[test]
    fn the_spellings_of_one_remote_agree() {
        let want = Some("github.com/sysevol-ai/codenib".to_owned());
        assert_eq!(
            normalize_remote("https://github.com/sysevol-ai/CodeNib.git"),
            want
        );
        assert_eq!(
            normalize_remote("git@github.com:sysevol-ai/CodeNib.git"),
            want
        );
        assert_eq!(
            normalize_remote("ssh://git@github.com:22/sysevol-ai/CodeNib"),
            want
        );
        assert_eq!(
            normalize_remote("https://x-access-token:abc@GitHub.com/sysevol-ai/CodeNib/"),
            want
        );
        assert_eq!(
            normalize_remote("/srv/git/thing.git"),
            Some("file:/srv/git/thing".to_owned())
        );
        assert_eq!(normalize_remote(""), None);
        assert_eq!(normalize_remote("https://github.com/"), None);
        assert_eq!(github_slug("github.com/a/b"), Some("a/b".to_owned()));
        assert_eq!(github_slug("gitlab.com/a/b"), None);
        assert_eq!(github_slug("github.com/a/b/c"), None);
    }

    #[test]
    fn reads_worktree_porcelain() {
        let text = "worktree /r\nHEAD 1111\nbranch refs/heads/main\n\nworktree /w/t\nHEAD 2222\nbranch refs/heads/codenib/task-01abc\nlocked\n\nworktree /w/d\nHEAD 3333\ndetached\nprunable gitdir file points to non-existent location\n";
        let trees = parse_worktrees(text);
        assert_eq!(trees.len(), 3);
        assert_eq!(trees[0].branch.as_deref(), Some("main"));
        assert_eq!(trees[1].branch.as_deref(), Some("codenib/task-01abc"));
        assert!(trees[1].locked);
        assert_eq!(trees[2].branch, None);
        assert!(trees[2].prunable);
        assert_eq!(
            task_of(trees[1].branch.as_deref()),
            Some("01ABC".to_owned())
        );
        assert_eq!(task_of(Some("main")), None);
    }

    #[test]
    fn names_folders_and_checks_branches() {
        assert_eq!(branch_folder("feat/ssh hosts"), "feat-ssh-hosts");
        assert_eq!(branch_folder("///"), "worktree");
        assert_eq!(
            worktree_destination("/Users/me/", "sysevol-ai/CodeNib", "feat/x"),
            "/Users/me/CodeNib/worktrees/sysevol-ai/CodeNib/feat-x"
        );
        assert_eq!(
            worktree_destination("/h", "../..", "b"),
            "/h/CodeNib/worktrees/repository/b"
        );
        assert!(valid_branch("feat/ssh-hosts"));
        assert!(!valid_branch("-x"));
        assert!(!valid_branch("a..b"));
        assert!(!valid_branch("a b"));
        assert!(!valid_branch("x.lock"));
    }

    #[test]
    fn reads_ssh_config_hosts() {
        let (hosts, includes) = parse_ssh_hosts(
            "Host gpu-box devbox\n  HostName 10.0.0.2\nHost *.internal !bad\nhost=build1 # comment\nInclude config.d/*\nMatch host x\n",
        );
        assert_eq!(hosts, vec!["gpu-box", "devbox", "build1"]);
        assert_eq!(includes, vec!["config.d/*"]);
        let home = temp_dir("ssh");
        std::fs::create_dir_all(home.join(".ssh/config.d")).unwrap();
        std::fs::write(
            home.join(".ssh/config"),
            "Include config.d/*.conf\nHost a\n",
        )
        .unwrap();
        std::fs::write(home.join(".ssh/config.d/one.conf"), "Host b c\n").unwrap();
        std::fs::write(home.join(".ssh/config.d/skip.txt"), "Host d\n").unwrap();
        assert_eq!(ssh_hosts(&home), vec!["a", "b", "c"]);
    }

    #[test]
    fn finds_identity_worktrees_and_changes() {
        let dir = repo("git");
        let exec = exec();
        let here = local(&dir);
        assert!(identity(&exec, &here).starts_with("root:"));
        sh(&dir, "git remote add origin git@github.com:Me/Thing.git");
        assert_eq!(identity(&exec, &here), "github.com/me/thing");
        let base = exec
            .git(&Host::Local, &here.path, &["rev-parse", "HEAD"])
            .unwrap()
            .trim()
            .to_owned();

        let tree = dir
            .parent()
            .unwrap()
            .join(format!("{}-wt", dir.file_name().unwrap().to_string_lossy()));
        let tree_path = tree.display().to_string();
        add_worktree(&exec, &here, &tree_path, "feat/one", Some("HEAD")).unwrap();
        let trees = worktrees(&exec, &here).unwrap();
        assert_eq!(trees.len(), 2);
        assert_eq!(trees[1].branch.as_deref(), Some("feat/one"));

        // The worktree changes line 2 of x.py and adds a file; main moves y.py.
        sh(
            &tree,
            "printf 'a\\nB\\nc\\nd\\n' > x.py && git commit -qam change && printf 'new\\n' > z.py",
        );
        sh(&dir, "printf 'two\\n' > y.py && git commit -qam main-moves");
        let main_head = exec
            .git(&Host::Local, &here.path, &["rev-parse", "HEAD"])
            .unwrap()
            .trim()
            .to_owned();
        sh(&tree, "printf 'uno\\n' > y.py");
        assert_eq!(dirty_count(&exec, &Host::Local, &tree_path).unwrap(), 2);

        let found = changes(&exec, &Host::Local, &tree_path, &main_head).unwrap();
        assert!(!found.need_fetch);
        assert!(base.starts_with(&found.merge_base) || found.merge_base.starts_with(&base));
        assert!(found.patch.contains("@@ -2 +2 @@"), "{}", found.patch);
        let mut files = found.files.clone();
        files.sort();
        assert_eq!(files, vec!["x.py", "y.py", "z.py"]);
        assert_eq!(found.moved, vec!["y.py"]);

        let unknown = changes(
            &exec,
            &Host::Local,
            &tree_path,
            "0123456789abcdef0123456789abcdef01234567",
        )
        .unwrap();
        assert!(unknown.need_fetch);
        assert!(changes(&exec, &Host::Local, &tree_path, "not-hex").is_err());

        assert!(remove_worktree(&exec, &here, &here.path, false).is_err());
        assert!(
            remove_worktree(&exec, &here, &tree_path, false).is_err(),
            "dirty worktree needs force"
        );
        remove_worktree(&exec, &here, &tree_path, true).unwrap();
        assert_eq!(worktrees(&exec, &here).unwrap().len(), 1);
        let _ = std::fs::remove_dir_all(&dir);
        let _ = std::fs::remove_dir_all(&tree);
    }

    #[test]
    fn notes_follow_the_wiki_without_overwriting() {
        let from = temp_dir("notes-from");
        let to = temp_dir("notes-to");
        std::fs::create_dir_all(from.join(".codenib/notes")).unwrap();
        std::fs::create_dir_all(to.join(".codenib/notes")).unwrap();
        std::fs::create_dir_all(from.join(".codenib/wiki/deep")).unwrap();
        std::fs::write(from.join(".codenib/wiki/deep/page.md"), "edit").unwrap();
        std::fs::write(from.join(".codenib/notes/a.md"), "old a").unwrap();
        std::fs::write(from.join(".codenib/notes/b.md"), "old b").unwrap();
        std::fs::write(to.join(".codenib/notes/b.md"), "new b").unwrap();
        let exec = exec();
        let carry = || {
            carry_notes(
                &exec,
                &Host::Local,
                &from.display().to_string(),
                &to.display().to_string(),
            )
        };
        carry().unwrap();
        // Again, with every file already there: nothing changes, no error
        // (macOS's `cp -n` exits 1 here).
        carry().unwrap();
        assert_eq!(
            std::fs::read_to_string(to.join(".codenib/wiki/deep/page.md")).unwrap(),
            "edit"
        );
        assert_eq!(
            std::fs::read_to_string(to.join(".codenib/notes/a.md")).unwrap(),
            "old a"
        );
        assert_eq!(
            std::fs::read_to_string(to.join(".codenib/notes/b.md")).unwrap(),
            "new b"
        );
        // Nothing to carry is not an error.
        let empty = temp_dir("notes-empty");
        carry_notes(
            &exec,
            &Host::Local,
            &empty.display().to_string(),
            &to.display().to_string(),
        )
        .unwrap();
        for dir in [from, to, empty] {
            let _ = std::fs::remove_dir_all(dir);
        }
    }

    #[test]
    fn remote_scripts_quote_and_parse() {
        let script = start_script(
            "codenib",
            "/home/me/it's",
            &["--preset".into(), "graph".into()],
        );
        assert!(script.contains(r"'/home/me/it'\''s'"));
        assert!(script.contains("--api-port 0 '--preset' 'graph'"));
        assert!(script.contains(
            "nohup $s env CODENIB_WIKI_PREWARM=0 CODENIB_WIKI_OPEN_FIRST=1 codenib wiki"
        ));
        // A link on the way to the folder stays out of what is indexed.
        assert!(script.contains(" wiki \"$(pwd -P)\" "));
        assert!(service_dir("/a").starts_with("$HOME/.codenib/app/"));
        assert_ne!(service_dir("/a"), service_dir("/b"));
        let status = parse_status(
            "#running\nIndexing…\nCodeNib API is ready: http://127.0.0.1:41234\n\nCodeNib Wiki is ready: http://127.0.0.1:3190/repo?session=k1\n",
            "CodeNib Wiki is ready: ",
        );
        assert!(status.running);
        assert_eq!(status.api_port, Some(41234));
        assert_eq!(
            status.ready.as_deref(),
            Some("http://127.0.0.1:3190/repo?session=k1")
        );
        let stopped = parse_status("#stopped\nTraceback\n", "CodeNib Wiki is ready: ");
        assert!(!stopped.running);
        assert_eq!(stopped.tail, vec!["Traceback"]);
    }

    #[test]
    fn local_commands_run_and_time_out() {
        let exec = exec();
        let ran = exec
            .run(
                &Host::Local,
                None,
                "sh",
                &["-c", "echo hi; echo oops >&2; exit 3"],
            )
            .unwrap();
        assert!(!ran.ok);
        assert_eq!(ran.out.trim(), "hi");
        assert_eq!(ran.err.trim(), "oops");
        let mut slow = Command::new("sh");
        slow.args(["-c", "sleep 5"]);
        assert!(finish(slow, Duration::from_millis(200)).is_err());
    }

    /// Over a real SSH server, when one is given:
    /// `CODENIB_TEST_SSH_CONFIG=<ssh config> CODENIB_TEST_SSH_HOST=<alias>`,
    /// and `CODENIB_TEST_REMOTE_CODENIB=<command>` to also start a Wiki there.
    #[test]
    fn works_over_ssh_when_a_test_host_is_given() {
        let (Ok(config), Ok(alias)) = (
            std::env::var("CODENIB_TEST_SSH_CONFIG"),
            std::env::var("CODENIB_TEST_SSH_HOST"),
        ) else {
            return;
        };
        let mut exec = exec();
        exec.ssh_options = vec!["-F".into(), config];
        // Socket paths are short (104 bytes on macOS); temp dirs may not be.
        exec.control_dir = PathBuf::from(format!("/tmp/cnctl-{}", std::process::id()));
        let host = Host::Ssh(alias.clone());
        let home = home(&exec, &host).unwrap();
        assert!(home.starts_with('/'));

        // git over ssh: worktrees and changes of a repository "on the host".
        let dir = repo("ssh");
        let there = Location {
            host: host.clone(),
            path: dir.display().to_string(),
        };
        assert!(identity(&exec, &there).starts_with("root:"));
        let tree = format!("{}-wt", dir.display());
        add_worktree(&exec, &there, &tree, "feat/ssh", None).unwrap();
        assert_eq!(worktrees(&exec, &there).unwrap().len(), 2);
        sh(Path::new(&tree), "printf 'a\\nB\\nc\\nd\\n' > x.py");
        let base = exec
            .git(&host, &there.path, &["rev-parse", "HEAD"])
            .unwrap()
            .trim()
            .to_owned();
        let found = changes(&exec, &host, &tree, &base).unwrap();
        assert_eq!(found.files, vec!["x.py"]);
        assert!(found.patch.contains("@@ -2 +2 @@"));
        remove_worktree(&exec, &there, &tree, true).unwrap();

        // A Wiki started there, found again, forwarded, and stopped.
        if let Ok(program) = std::env::var("CODENIB_TEST_REMOTE_CODENIB") {
            let path = there.path.clone();
            let started = finish(
                exec.remote_script(&alias, &start_script(&program, &path, &[])),
                Duration::from_secs(60),
            )
            .unwrap();
            assert!(started.ok, "{}", started.err);
            assert_eq!(started.out.trim(), "started");
            let again = finish(
                exec.remote_script(&alias, &start_script(&program, &path, &[])),
                Duration::from_secs(60),
            )
            .unwrap();
            assert_eq!(again.out.trim(), "running");
            let deadline = Instant::now() + Duration::from_secs(240);
            let service = loop {
                let ran = finish(
                    exec.remote_script(&alias, &status_script(&path)),
                    Duration::from_secs(30),
                )
                .unwrap();
                let service = parse_status(&ran.out, "CodeNib Wiki is ready: ");
                if service.ready.is_some() && service.api_port.is_some() {
                    break service;
                }
                assert!(service.running, "stopped: {:?}", service.tail);
                assert!(Instant::now() < deadline, "not ready: {:?}", service.tail);
                thread::sleep(Duration::from_millis(1000));
            };
            let local = std::net::TcpListener::bind(("127.0.0.1", 0))
                .unwrap()
                .local_addr()
                .unwrap()
                .port();
            let mut tunnel = exec
                .tunnel(&alias, local, service.api_port.unwrap())
                .spawn()
                .unwrap();
            let up = Instant::now() + Duration::from_secs(20);
            let mut answered = false;
            while Instant::now() < up {
                if let Ok(mut stream) = std::net::TcpStream::connect(("127.0.0.1", local)) {
                    use std::io::Write;
                    let _ =
                        stream.write_all(b"GET /api/health HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n");
                    let mut reply = String::new();
                    let _ = stream.read_to_string(&mut reply);
                    if reply.starts_with("HTTP/1") && reply.contains(" 200 ") {
                        answered = true;
                        break;
                    }
                }
                thread::sleep(Duration::from_millis(200));
            }
            let _ = tunnel.kill();
            let _ = tunnel.wait();
            // Every connection to the host cut: the service is still there,
            // and the same local port reaches it again.
            if let Ok(cut) = std::env::var("CODENIB_TEST_CUT_SSH") {
                let _ = Command::new("sh").args(["-c", &cut]).status();
                thread::sleep(Duration::from_secs(2));
                let remote = service.api_port.unwrap();
                let mut again = crate::checkouts::open_tunnel(&exec, &alias, local, remote)
                    .expect("the forward opens again");
                let ran = finish(
                    exec.remote_script(&alias, &status_script(&path)),
                    Duration::from_secs(30),
                )
                .unwrap();
                assert!(parse_status(&ran.out, "CodeNib Wiki is ready: ").running);
                let _ = again.kill();
                let _ = again.wait();
            }
            finish(
                exec.remote_script(&alias, &stop_script(&path)),
                Duration::from_secs(30),
            )
            .unwrap();
            let after = finish(
                exec.remote_script(&alias, &status_script(&path)),
                Duration::from_secs(30),
            )
            .unwrap();
            assert!(!parse_status(&after.out, "x").running);
            assert!(answered, "the forwarded API did not answer");
        }
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn opens_a_checkout_in_herdr_here_or_on_a_host() {
        let here = herdr_line(&Host::Local, "/Users/me/it's", "feat/x");
        assert!(here.starts_with(
            "herdr workspace create --cwd '/Users/me/it'\\''s' --label 'feat/x' --focus"
        ));
        assert!(here.ends_with("exec herdr"));
        let there = herdr_line(&Host::Ssh("box".into()), "/srv/x", "main");
        assert!(there.starts_with("ssh 'box' "));
        assert!(there.contains("herdr workspace create"));
        assert!(there.ends_with("exec herdr --remote 'box'"));
    }

    #[test]
    fn tunnels_on_a_connection_of_their_own() {
        let args: Vec<String> = exec()
            .tunnel("box", 5000, 6000)
            .get_args()
            .map(|a| a.to_string_lossy().into_owned())
            .collect();
        assert!(args.contains(&"ControlMaster=no".to_owned()));
        assert!(!args.iter().any(|a| a == "ControlMaster=auto"));
        assert!(args.contains(&"127.0.0.1:5000:127.0.0.1:6000".to_owned()));
        assert!(args.contains(&"Compression=yes".to_owned()));
        assert!(args.contains(&"IPQoS=af21".to_owned()));
        assert_eq!(args.last().map(String::as_str), Some("box"));
    }

    #[test]
    fn remote_commands_wrap_in_a_login_shell() {
        let exec = exec();
        let command = exec.command(&Host::Ssh("box".into()), Some("/w/x y"), "git", &["status"]);
        let args: Vec<String> = command
            .get_args()
            .map(|a| a.to_string_lossy().into_owned())
            .collect();
        assert!(args.contains(&"BatchMode=yes".to_owned()));
        let last = args.last().unwrap();
        assert!(last.starts_with("sh -c "));
        assert!(last.contains("x y"));
        assert!(
            args.iter().position(|a| a == "--").unwrap()
                < args.iter().position(|a| a == "box").unwrap()
        );
    }
}
