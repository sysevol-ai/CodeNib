//! CodeNib for macOS.
//!
//! One window shows every repository the person added. For each repository
//! the app runs `codenib wiki` in the background, started when the repository
//! is first opened and stopped when the app quits. The window never talks to
//! those services itself: the `api` command forwards its requests to the
//! repository's service on 127.0.0.1 with the session key, so the key stays in
//! this process and the page needs no cross-origin access. Nothing leaves the
//! machine; tasks run on the person's own Claude Code.

mod accounts;
mod checkouts;
mod github;
mod outside;
mod placing;
mod terminal_env;
mod update;
mod usage;
mod workbench;

use std::collections::{HashMap, HashSet};
use std::io::{BufRead, BufReader, Read};
use std::net::TcpListener;
use std::os::unix::fs::PermissionsExt;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use tauri::{AppHandle, Emitter, Manager, RunEvent};
use tauri_plugin_dialog::DialogExt;
use tokio::sync::Semaphore;

/// The line `codenib wiki` prints once both of its services answer.
const READY: &str = "CodeNib Wiki is ready: ";
/// How long one forwarded request may take. Opening a page that is not
/// written yet, or writing one again, waits for the person's agent and for
/// pages written before it: 87 s of model calls took over 15 minutes behind
/// the background writer, so five minutes reported a failure that was not one.
const API_TIMEOUT: Duration = Duration::from_secs(20 * 60);
/// A read is asked again on the window's next look, so one that got lost is
/// given up long before a change would be.
const READ_TIMEOUT: Duration = Duration::from_secs(120);
/// How many reads one project may have open. The rest wait without a thread:
/// all projects share one pool of threads, and one that stopped answering once
/// filled it, so a message to any other waited minutes to be sent.
const READS_AT_ONCE: usize = 24;
/// The longest answer read from a service, in bytes.
const MAX_ANSWER: u64 = 96 * 1024 * 1024;
/// The last lines of a starting service, kept to explain a failure.
const TAIL: usize = 12;

/// A repository the person added, as it is saved between launches.
///
/// `path` is its Wiki source: the checkout the Wiki is built on, a folder on
/// this Mac or `alias:/path` on an SSH host. Its other checkouts are the
/// worktrees git lists for it and for each of `clones`.
#[derive(Clone, Serialize, Deserialize)]
struct RepoConfig {
    path: String,
    /// The repository's identity: its normalised origin, else its first
    /// commit (see `workbench::identity`). Filled in when first known.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    id: Option<String>,
    /// Other clones of the same repository (keys), here or on hosts.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    clones: Vec<String>,
    /// Have Claude Code write the pages. Kept for repositories saved before
    /// `writer`; it means `writer: "claude-code"`.
    #[serde(default, skip_serializing)]
    generate: bool,
    /// The agent that writes the pages (`--writer`): "claude-code" or "codex".
    #[serde(default, skip_serializing_if = "Option::is_none")]
    writer: Option<String>,
    /// The GitHub repository the folder was cloned from, as `owner/repo`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    remote: Option<String>,
}

impl RepoConfig {
    fn writer(&self) -> Option<&str> {
        match self.writer.as_deref() {
            Some(w) if accounts::Agent::parse(w).is_some_and(accounts::Agent::writes_wiki) => {
                Some(w)
            }
            Some(_) => None,
            None if self.generate => Some("claude-code"),
            None => None,
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
enum Status {
    Stopped,
    Starting,
    Ready,
    Failed,
}

/// The service behind one repository.
struct Backend {
    status: Status,
    child: Option<Child>,
    /// For a Wiki on a host: the `ssh -L` that forwards `api_port` to it.
    tunnel: Option<Child>,
    /// Which start this is, so a stopped start's thread lets go.
    generation: u64,
    api_port: u16,
    session: String,
    error: String,
    lines: Vec<String>,
}

impl Backend {
    fn stopped() -> Self {
        Backend {
            status: Status::Stopped,
            child: None,
            tunnel: None,
            generation: 0,
            api_port: 0,
            session: String::new(),
            error: String::new(),
            lines: Vec::new(),
        }
    }
}

#[derive(Default)]
struct State {
    repos: Mutex<Vec<RepoConfig>>,
    hosts: Mutex<Vec<checkouts::HostConfig>>,
    backends: Mutex<HashMap<String, Backend>>,
    generation: AtomicU64,
    github: github::Session,
    /// Set to stop a device sign-in that is waiting for the person.
    device_cancel: AtomicBool,
    /// The projects on their way to a machine.
    placing: Mutex<Vec<checkouts::Placing>>,
    /// How many reads each project has open: see `READS_AT_ONCE`.
    reads: Mutex<HashMap<String, Arc<Semaphore>>>,
}

/// What the window knows about one repository.
#[derive(Clone, Serialize)]
struct RepoView {
    path: String,
    name: String,
    /// The app's own repository, where the person talks to CodeNib itself.
    home: bool,
    id: Option<String>,
    /// "This Mac" or the host's alias, for the Wiki source.
    host: String,
    alias: Option<String>,
    clones: Vec<String>,
    generate: bool,
    writer: Option<String>,
    remote: Option<String>,
    /// A folder git keeps nothing of: an agent has no copy to work on.
    no_git: bool,
    /// For a project saved on a folder of a repository: the repository's top,
    /// which is where agents work.
    part_of: Option<String>,
    status: Status,
    error: String,
    /// The latest line the service printed while starting.
    line: String,
}

/// The project a chosen folder belongs to, by the path it is saved under.
#[derive(Clone, Serialize)]
struct Added {
    #[serde(flatten)]
    project: RepoView,
    /// The folder, when it is another checkout of a project already here.
    joined: Option<String>,
    /// The folder, when it is part of the repository that was opened instead.
    part: Option<String>,
}

impl Added {
    fn project(project: RepoView) -> Self {
        Self {
            project,
            joined: None,
            part: None,
        }
    }
}

#[derive(Clone, Serialize)]
struct Progress {
    repo: String,
    line: String,
}

#[derive(Serialize)]
struct Setup {
    /// Where `codenib` was found, if it was.
    codenib: Option<String>,
    /// What `codenib --version` printed.
    version: Option<String>,
    /// True when the app runs the CodeNib it ships inside itself.
    bundled: bool,
    /// Where herdr is on this Mac, when it is installed.
    herdr: Option<String>,
}

/// How to run CodeNib: the Python inside the app, or a `codenib` command.
struct Runner {
    program: PathBuf,
    /// Arguments before CodeNib's own, such as `-m codenib`.
    prefix: &'static [&'static str],
    /// A folder to put first on PATH, so the runtime's own tools are found.
    bin: Option<PathBuf>,
    bundled: bool,
}

impl Runner {
    fn command(&self, search: &str) -> Command {
        let mut command = Command::new(&self.program);
        command.args(self.prefix);
        let path = match &self.bin {
            Some(bin) => format!("{}:{search}", bin.display()),
            None => search.to_owned(),
        };
        command.env("PATH", path).envs(terminal_env::network());
        if self.bundled {
            // The app's runtime must not pick up the person's own packages,
            // and its folder may be read-only.
            command
                .env("PYTHONNOUSERSITE", "1")
                .env("PYTHONDONTWRITEBYTECODE", "1");
        }
        command
    }
}

/// The Python that the app bundle carries, with CodeNib installed into it.
fn bundled_python(app: &AppHandle) -> Option<PathBuf> {
    let python = app
        .path()
        .resource_dir()
        .ok()?
        .join("python/bin/python3.12");
    is_executable(&python).then_some(python)
}

/// `CODENIB_BIN` when set, else the app's own CodeNib, else one on the path.
fn runner(app: &AppHandle, search: &str) -> Option<Runner> {
    if let Ok(explicit) = std::env::var("CODENIB_BIN") {
        let explicit = PathBuf::from(explicit);
        if is_executable(&explicit) {
            return Some(Runner {
                program: explicit,
                prefix: &[],
                bin: None,
                bundled: false,
            });
        }
    }
    if let Some(python) = bundled_python(app) {
        let bin = python.parent().map(Path::to_path_buf);
        return Some(Runner {
            program: python,
            // -P: it is started in the project, whose own random.py or
            // codenib/ must not stand in for Python's or the app's.
            prefix: &["-P", "-m", "codenib"],
            bin,
            bundled: true,
        });
    }
    find_codenib(search).map(|program| Runner {
        program,
        prefix: &[],
        bin: None,
        bundled: false,
    })
}

/// The address in a `codenib wiki` ready line, when the line is one.
fn ready_url(line: &str) -> Option<&str> {
    let start = line.find(READY)? + READY.len();
    let url = line[start..].trim();
    let local = url.starts_with("http://127.0.0.1:") || url.starts_with("http://localhost:");
    local.then_some(url)
}

/// The session key in a ready address.
fn session_key(url: &str) -> Option<&str> {
    let query = url.split_once('?')?.1;
    query
        .split('&')
        .find_map(|pair| pair.strip_prefix("session="))
        .filter(|key| {
            !key.is_empty()
                && key
                    .chars()
                    .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
        })
}

/// A request path the window may forward: CodeNib's API on one repository.
fn forwardable(path: &str) -> bool {
    path.starts_with("/api/")
        && !path.contains("..")
        && !path.contains("://")
        && !path.chars().any(|c| c.is_whitespace() || c == '#')
}

/// With CODENIB_LAUNCH_TIMES set, as the launch check does, say how long
/// after the start each step came.
fn launched(step: &str) {
    static START: std::sync::OnceLock<Instant> = std::sync::OnceLock::new();
    let start = START.get_or_init(Instant::now);
    if std::env::var_os("CODENIB_LAUNCH_TIMES").is_some() {
        eprintln!("{:5.2} s  {step}", start.elapsed().as_secs_f64());
    }
}

/// The search path a terminal would have.
///
/// An app opened from the Dock gets a minimal PATH, without the folders that
/// `uv`, `pipx`, Homebrew and Claude Code install into, so the terminal's
/// PATH comes first and the usual install folders are added after it.
fn search_path() -> String {
    static FOUND: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    FOUND.get_or_init(compute_search_path).clone()
}

fn compute_search_path() -> String {
    let home = std::env::var("HOME").unwrap_or_default();
    let mut folders: Vec<String> = Vec::new();
    if let Some(path) = &terminal_env::terminal().path {
        folders.extend(path.split(':').map(str::to_owned));
    }
    if let Ok(own) = std::env::var("PATH") {
        folders.extend(own.split(':').map(str::to_owned));
    }
    folders.extend([
        format!("{home}/.local/bin"),
        "/opt/homebrew/bin".to_owned(),
        "/usr/local/bin".to_owned(),
        "/usr/bin".to_owned(),
        "/bin".to_owned(),
    ]);
    let mut seen = HashSet::new();
    folders.retain(|folder| !folder.is_empty() && seen.insert(folder.clone()));
    folders.join(":")
}

fn is_executable(path: &Path) -> bool {
    path.metadata()
        .map(|meta| meta.is_file() && meta.permissions().mode() & 0o111 != 0)
        .unwrap_or(false)
}

/// The first `program` on the path, as a string.
fn find_program(search: &str, program: &str) -> Option<String> {
    search
        .split(':')
        .map(|folder| Path::new(folder).join(program))
        .find(|candidate| is_executable(candidate))
        .map(|path| path.display().to_string())
}

/// The first `codenib` on the path.
fn find_codenib(search: &str) -> Option<PathBuf> {
    search
        .split(':')
        .map(|folder| Path::new(folder).join("codenib"))
        .find(|candidate| is_executable(candidate))
}

fn free_port() -> Result<u16, String> {
    TcpListener::bind(("127.0.0.1", 0))
        .and_then(|listener| listener.local_addr())
        .map(|address| address.port())
        .map_err(|error| format!("no free local port: {error}"))
}

/// Ask `codenib wiki` and everything it started to stop, then make sure.
fn stop(mut child: Child) {
    let group = child.id() as libc::pid_t;
    // SAFETY: the child leads its own process group (`process_group(0)`).
    unsafe { libc::killpg(group, libc::SIGINT) };
    let deadline = Instant::now() + Duration::from_secs(8);
    while Instant::now() < deadline {
        if matches!(child.try_wait(), Ok(Some(_))) {
            return;
        }
        thread::sleep(Duration::from_millis(100));
    }
    // SAFETY: as above.
    unsafe { libc::killpg(group, libc::SIGKILL) };
    let _ = child.wait();
}

/// `codenib wiki` services this app started and then lost: the app was
/// killed (not quit), so their parent is now launchd. Each leads its own
/// process group; the pids of those groups.
fn orphaned_services(ps_output: &str, python: &str) -> Vec<libc::pid_t> {
    ps_output
        .lines()
        .filter_map(|line| {
            let mut fields = line.split_whitespace();
            let pid: libc::pid_t = fields.next()?.parse().ok()?;
            let ppid: libc::pid_t = fields.next()?.parse().ok()?;
            let pgid: libc::pid_t = fields.next()?.parse().ok()?;
            let command: Vec<&str> = fields.collect();
            let ours = command.first() == Some(&python)
                && command.windows(3).any(|w| w == ["-m", "codenib", "wiki"]);
            (ours && ppid == 1 && pgid == pid).then_some(pid)
        })
        .collect()
}

/// Stop services left behind by an earlier run of this app, so a repository
/// never has two Wikis (and two writers) at once.
fn sweep_orphaned_services(app: &AppHandle) {
    let Some(python) = bundled_python(app) else {
        return;
    };
    let python = python.to_string_lossy().into_owned();
    thread::spawn(move || {
        let Ok(out) = std::process::Command::new("/bin/ps")
            .args(["-axo", "pid=,ppid=,pgid=,command="])
            .output()
        else {
            return;
        };
        let groups = orphaned_services(&String::from_utf8_lossy(&out.stdout), &python);
        for group in &groups {
            eprintln!("CodeNib: stopping a Wiki service left by an earlier run (pid {group})");
            // SAFETY: each is the leader of its own process group.
            unsafe { libc::killpg(*group, libc::SIGINT) };
        }
        if groups.is_empty() {
            return;
        }
        thread::sleep(Duration::from_secs(8));
        for group in groups {
            // SAFETY: as above; a group that already exited is ignored.
            unsafe { libc::killpg(group, libc::SIGKILL) };
        }
    });
}

fn repo_name(path: &str) -> String {
    Path::new(path)
        .file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_else(|| path.to_owned())
}

/// Set to a folder to keep the app's saved settings there instead of the
/// person's own, as a test of the app does.
const CONFIG_DIR_ENV: &str = "CODENIB_CONFIG_DIR";
/// Set to a folder to write the services' logs there instead of
/// ~/Library/Logs/CodeNib.
const LOG_DIR_ENV: &str = "CODENIB_LOG_DIR";
/// Set to a saved repository's path to open it at launch, as a test of the
/// app does; otherwise only the repository last open starts by itself.
const OPEN_REPO_ENV: &str = "CODENIB_OPEN_REPO";

fn env_dir(name: &str) -> Option<PathBuf> {
    std::env::var_os(name)
        .filter(|value| !value.is_empty())
        .map(PathBuf::from)
}

/// Where the app keeps its saved repositories and hosts.
pub(crate) fn config_dir(app: &AppHandle) -> Option<PathBuf> {
    env_dir(CONFIG_DIR_ENV).or_else(|| app.path().app_config_dir().ok())
}

fn config_file(app: &AppHandle) -> Option<PathBuf> {
    config_dir(app).map(|folder| folder.join("repositories.json"))
}

fn load_repos(app: &AppHandle) -> Vec<RepoConfig> {
    config_file(app)
        .and_then(|file| std::fs::read(file).ok())
        .and_then(|bytes| serde_json::from_slice::<Vec<RepoConfig>>(&bytes).ok())
        .unwrap_or_default()
}

fn save_repos(app: &AppHandle, repos: &[RepoConfig]) {
    if let Some(file) = config_file(app) {
        if let Some(folder) = file.parent() {
            let _ = std::fs::create_dir_all(folder);
        }
        if let Ok(bytes) = serde_json::to_vec_pretty(repos) {
            let _ = std::fs::write(file, bytes);
        }
    }
}

/// Where in git a project of this Mac is; None for one on a host, which was
/// asked when it was added, and for one git cannot answer for.
fn in_git(path: &str) -> Option<workbench::InGit> {
    workbench::parse_key(path)
        .filter(|at| at.host == workbench::Host::Local)
        .and_then(|at| workbench::in_git(&checkouts::exec(), &at).ok())
}

fn view(state: &State, config: &RepoConfig) -> RepoView {
    // Only of a project in use: another's disk may be away.
    let in_use = state
        .backends
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .get(&config.path)
        .is_some_and(|b| b.status != Status::Stopped);
    let in_git = in_use.then(|| in_git(&config.path)).flatten();
    let backends = state.backends.lock().unwrap_or_else(|e| e.into_inner());
    let backend = backends.get(&config.path);
    let writer = config.writer().map(str::to_owned);
    let host = workbench::parse_key(&config.path)
        .map(|l| l.host)
        .unwrap_or(workbench::Host::Local);
    let home = outside::is_home(&config.path);
    RepoView {
        path: config.path.clone(),
        home,
        name: match &config.remote {
            _ if home => "CodeNib".to_owned(),
            Some(remote) => remote.clone(),
            None => repo_name(&config.path),
        },
        id: config.id.clone(),
        host: host.label(),
        alias: host.alias().map(str::to_owned),
        clones: config.clones.clone(),
        generate: writer.is_some(),
        writer,
        remote: config.remote.clone(),
        no_git: in_git == Some(workbench::InGit::Nowhere),
        part_of: match in_git {
            Some(workbench::InGit::Part(top)) => Some(top),
            _ => None,
        },
        status: backend.map_or(Status::Stopped, |b| b.status),
        error: backend.map(|b| b.error.clone()).unwrap_or_default(),
        line: backend
            .and_then(|b| b.lines.last().cloned())
            .unwrap_or_default(),
    }
}

/// A progress line for the window while a service starts.
fn progress(app: &AppHandle, path: &str, line: &str) {
    let _ = app.emit(
        "codenib://progress",
        Progress {
            repo: path.to_owned(),
            line: line.to_owned(),
        },
    );
}

fn announce(app: &AppHandle, path: &str) {
    let state = app.state::<State>();
    let config = state
        .repos
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .iter()
        .find(|repo| repo.path == path)
        .cloned();
    if let Some(config) = config {
        let _ = app.emit("codenib://status", view(&state, &config));
    }
}

/// Start the repository's service unless it is running or starting.
fn start_backend(app: &AppHandle, config: &RepoConfig) -> Result<(), String> {
    let state = app.state::<State>();
    // The check and the claim are one step: two calls at once (the app's
    // own start and the window asking for the repository it shows) used to
    // both pass the check and start two services, and the window then held
    // one's port with the other's session key, every request refused.
    let generation = {
        let mut backends = state
            .backends
            .lock()
            .map_err(|_| "app state is unavailable")?;
        if let Some(backend) = backends.get(&config.path) {
            if matches!(backend.status, Status::Starting | Status::Ready) {
                return Ok(());
            }
        }
        let generation = state.generation.fetch_add(1, Ordering::SeqCst) + 1;
        let mut backend = Backend::stopped();
        backend.status = Status::Starting;
        backend.generation = generation;
        backends.insert(config.path.clone(), backend);
        generation
    };
    // A start that fails before its service runs gives the slot back.
    let fail = |error: String| -> Result<(), String> {
        if let Ok(mut backends) = state.backends.lock() {
            if let Some(backend) = backends.get_mut(&config.path) {
                if backend.generation == generation {
                    backend.status = Status::Failed;
                    backend.error = error.clone();
                }
            }
        }
        announce(app, &config.path);
        Err(error)
    };
    if workbench::parse_key(&config.path).is_some_and(|l| l.host != workbench::Host::Local) {
        begin_log(&config.path, "codenib wiki (on an SSH host)");
        announce(app, &config.path);
        checkouts::start_remote(app, config, generation);
        return Ok(());
    }
    let repo = workbench::real_folder(Path::new(&config.path));
    if !repo.is_dir() {
        return fail(format!("{} is not a folder any more", config.path));
    }
    let search = search_path();
    let Some(runner) = runner(app, &search) else {
        return fail("CodeNib is not available in this app".to_owned());
    };
    let (port, api_port) = match (free_port(), free_port()) {
        (Ok(port), Ok(api_port)) => (port, api_port),
        (Err(error), _) | (_, Err(error)) => return fail(error),
    };
    let mut command = runner.command(&search);
    // Pages are written when the person asks for one, or all of them once
    // they turn on "write all pages" (the API's switch), not at every start.
    command.env("CODENIB_WIKI_PREWARM", "0");
    command
        .arg("wiki")
        .arg(&repo)
        .args(["--no-open", "--port", &port.to_string()])
        .args(["--api-port", &api_port.to_string()]);
    // Every project gets search and the symbol graph; both are built once the
    // window is open, so there is nothing to choose or wait for.
    command
        .env("CODENIB_WIKI_OPEN_FIRST", "1")
        .args(["--preset", "graph"]);
    if let Some(writer) = config.writer() {
        command.args(["--writer", writer]);
    }
    begin_log(&config.path, &format!("{:?}", command).replace('"', ""));
    let mut child = match command
        .current_dir(&repo)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .process_group(0)
        .spawn()
    {
        Ok(child) => child,
        Err(error) => return fail(format!("could not start CodeNib: {error}")),
    };
    launched("the repository's service was started");
    let stdout = child.stdout.take();
    let stderr = child.stderr.take();
    {
        let mut backends = state
            .backends
            .lock()
            .map_err(|_| "app state is unavailable")?;
        match backends.get_mut(&config.path) {
            // Still this start's slot: the service is its own.
            Some(backend) if backend.generation == generation => {
                backend.child = Some(child);
                backend.api_port = api_port;
            }
            // Stopped or started again meanwhile: this service is not wanted.
            _ => {
                thread::spawn(move || stop(child));
                return Ok(());
            }
        }
    }
    announce(app, &config.path);
    watch(app.clone(), config.path.clone(), generation, stdout);
    watch(app.clone(), config.path.clone(), generation, stderr);
    supervise(app.clone(), config.path.clone(), generation);
    Ok(())
}

/// Where a repository's service output is kept:
/// ~/Library/Logs/CodeNib/<folder>-<hash>.log, one file per repository
/// (or in `CODENIB_LOG_DIR` when that is set).
fn log_file(path: &str) -> Option<PathBuf> {
    use std::hash::{Hash, Hasher};
    let folder = match env_dir(LOG_DIR_ENV) {
        Some(folder) => folder,
        None => Path::new(&std::env::var("HOME").ok()?).join("Library/Logs/CodeNib"),
    };
    let mut hasher = std::collections::hash_map::DefaultHasher::new();
    path.hash(&mut hasher);
    let name: String = repo_name(path)
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' || c == '_' {
                c
            } else {
                '_'
            }
        })
        .collect();
    Some(folder.join(format!("{name}-{:08x}.log", hasher.finish() as u32)))
}

/// A line as it goes into the log: never with the session key in it.
fn loggable(line: &str) -> String {
    match line.find("session=") {
        Some(at) => {
            let rest = &line[at + "session=".len()..];
            let end = rest
                .find(|c: char| !(c.is_ascii_alphanumeric() || c == '_' || c == '-'))
                .unwrap_or(rest.len());
            format!("{}session=…{}", &line[..at], &rest[end..])
        }
        None => line.to_owned(),
    }
}

/// Start a fresh log for a service that is starting.
fn begin_log(path: &str, argv: &str) {
    let Some(file) = log_file(path) else { return };
    if let Some(folder) = file.parent() {
        let _ = std::fs::create_dir_all(folder);
    }
    let started = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let _ = std::fs::write(
        &file,
        format!("# started at unix time {started}\n# {argv}\n"),
    );
}

fn append_log(path: &str, line: &str) {
    use std::io::Write;
    if let Some(file) = log_file(path) {
        if let Ok(mut out) = std::fs::OpenOptions::new()
            .append(true)
            .create(true)
            .open(file)
        {
            let _ = writeln!(out, "{}", loggable(line));
        }
    }
}

/// Read a service's output: progress lines while it starts, and its address.
fn watch<R: Read + Send + 'static>(
    app: AppHandle,
    path: String,
    generation: u64,
    stream: Option<R>,
) {
    let Some(stream) = stream else { return };
    thread::spawn(move || {
        for line in BufReader::new(stream).lines().map_while(Result::ok) {
            let line = line.trim_end().to_owned();
            append_log(&path, &line);
            if line.is_empty() {
                continue;
            }
            let mut became_ready = false;
            {
                let state = app.state::<State>();
                let mut backends = state.backends.lock().unwrap_or_else(|e| e.into_inner());
                // Another start's service (stopped, or replaced) never
                // changes this one's record.
                if let Some(backend) = backends
                    .get_mut(&path)
                    .filter(|backend| backend.generation == generation)
                {
                    if let Some(key) = ready_url(&line).and_then(session_key) {
                        if backend.status == Status::Starting {
                            backend.session = key.to_owned();
                            backend.status = Status::Ready;
                            became_ready = true;
                        }
                    }
                    if backend.status == Status::Starting {
                        backend.lines.push(line.clone());
                        let excess = backend.lines.len().saturating_sub(TAIL);
                        backend.lines.drain(..excess);
                    }
                }
            }
            if became_ready {
                announce(&app, &path);
            } else {
                let _ = app.emit(
                    "codenib://progress",
                    Progress {
                        repo: path.clone(),
                        line: line.clone(),
                    },
                );
            }
        }
    });
}

/// Notice when a service stops on its own, and say why.
fn supervise(app: AppHandle, path: String, generation: u64) {
    thread::spawn(move || loop {
        thread::sleep(Duration::from_millis(500));
        let ended = {
            let state = app.state::<State>();
            let mut backends = state.backends.lock().unwrap_or_else(|e| e.into_inner());
            let Some(backend) = backends
                .get_mut(&path)
                .filter(|backend| backend.generation == generation)
            else {
                return;
            };
            let Some(child) = backend.child.as_mut() else {
                return;
            };
            match child.try_wait() {
                Ok(Some(status)) => {
                    backend.child = None;
                    backend.status = Status::Failed;
                    let tail = backend.lines.iter().rev().take(4).rev().cloned();
                    let tail: Vec<String> = tail.collect();
                    append_log(&path, &format!("# CodeNib stopped ({status})"));
                    let log = log_file(&path)
                        .map(|file| {
                            format!(
                                " Log: {}",
                                file.display().to_string().replacen(
                                    &std::env::var("HOME").unwrap_or_default(),
                                    "~",
                                    1
                                )
                            )
                        })
                        .unwrap_or_default();
                    backend.error = if tail.is_empty() {
                        format!("CodeNib stopped ({status}).{log}")
                    } else {
                        format!("CodeNib stopped ({status}): {}.{log}", tail.join(" · "))
                    };
                    true
                }
                Ok(None) => false,
                Err(_) => false,
            }
        };
        if ended {
            announce(&app, &path);
            return;
        }
    });
}

/// Stop the service behind a repository. A Wiki on a host only loses its
/// connection here; it keeps running there (see `checkouts`).
fn stop_backend(app: &AppHandle, path: &str) {
    let (child, tunnel) = {
        let state = app.state::<State>();
        let mut backends = state.backends.lock().unwrap_or_else(|e| e.into_inner());
        match backends.remove(path) {
            Some(mut backend) => (backend.child.take(), backend.tunnel.take()),
            None => (None, None),
        }
    };
    if let Some(child) = child {
        stop(child);
    }
    if let Some(mut tunnel) = tunnel {
        let _ = tunnel.kill();
        let _ = tunnel.wait();
    }
}

fn is_remote(path: &str) -> bool {
    workbench::parse_key(path).is_some_and(|l| l.host != workbench::Host::Local)
}

fn find_repo(app: &AppHandle, path: &str) -> Result<RepoConfig, String> {
    app.state::<State>()
        .repos
        .lock()
        .map_err(|_| "app state is unavailable")?
        .iter()
        .find(|repo| repo.path == path)
        .cloned()
        .ok_or_else(|| format!("{path} is not in CodeNib"))
}

/// Zoom the window's page, as a browser's View > Zoom does: text and layout
/// grow together, and menus and popovers stay where they belong.
#[tauri::command]
fn set_zoom(window: tauri::WebviewWindow, level: f64) -> Result<(), String> {
    window
        .set_zoom(level.clamp(0.5, 2.0))
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn setup_status(app: AppHandle) -> Result<Setup, String> {
    off_the_workers(move || setup(app)).await
}

fn setup(app: AppHandle) -> Setup {
    let search = search_path();
    let Some(runner) = runner(&app, &search) else {
        return Setup {
            codenib: None,
            version: None,
            bundled: false,
            herdr: find_program(&search, "herdr"),
        };
    };
    let version = runner
        .command(&search)
        .arg("--version")
        .stdin(Stdio::null())
        .output()
        .ok()
        .filter(|output| output.status.success())
        .and_then(|output| String::from_utf8(output.stdout).ok())
        .map(|text| text.trim().to_owned())
        .filter(|text| !text.is_empty());
    Setup {
        codenib: Some(runner.program.display().to_string()),
        version,
        bundled: runner.bundled,
        herdr: find_program(&search, "herdr"),
    }
}

/// The repository to open at launch in place of the one last open, if any.
#[tauri::command]
fn launch_repository() -> Option<String> {
    launched("the window asked what to open");
    asked_repository()
}

fn asked_repository() -> Option<String> {
    std::env::var(OPEN_REPO_ENV)
        .ok()
        .filter(|path| !path.is_empty())
}

fn shown_file(app: &AppHandle) -> Option<PathBuf> {
    config_dir(app).map(|folder| folder.join("last-shown"))
}

/// The window shows this repository, or none: the next launch starts its
/// service without waiting for the window to load and ask.
#[tauri::command]
fn shows_repository(app: AppHandle, path: Option<String>) {
    let Some(file) = shown_file(&app) else { return };
    let _ = match path {
        Some(path) => std::fs::write(file, path),
        None => std::fs::remove_file(file),
    };
}

/// Which saved repository to start at launch: the one asked for, else the one
/// last shown. Not one on a host, whose sign-in may ask the person something.
fn first_to_start(
    repos: &[RepoConfig],
    asked: Option<String>,
    shown: Option<String>,
) -> Option<RepoConfig> {
    let path = asked.or(shown)?;
    repos
        .iter()
        .find(|repo| repo.path == path && !is_remote(&repo.path))
        .cloned()
}

fn start_first(app: &AppHandle, repos: &[RepoConfig]) {
    let shown = shown_file(app).and_then(|file| std::fs::read_to_string(file).ok());
    if let Some(config) = first_to_start(repos, asked_repository(), shown) {
        let app = app.clone();
        // A failure is kept as the repository's status, for the window to show.
        thread::spawn(move || start_backend(&app, &config));
    }
}

#[tauri::command]
fn repositories(app: AppHandle) -> Vec<RepoView> {
    let state = app.state::<State>();
    let repos = state
        .repos
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    repos.iter().map(|repo| view(&state, repo)).collect()
}

#[tauri::command]
async fn pick_folder(app: AppHandle) -> Option<String> {
    app.dialog()
        .file()
        .set_title("Open a project")
        .blocking_pick_folder()
        .and_then(|picked| picked.into_path().ok())
        .map(|path| path.display().to_string())
}

/// Add a repository by one of its checkouts: a folder on this Mac or
/// `alias:/path` on a host. A folder of a repository opens the repository. A
/// checkout of a repository already in CodeNib joins that repository (one Wiki
/// per repository) instead of adding another.
#[tauri::command]
async fn add_repository(
    app: AppHandle,
    path: String,
    writer: Option<String>,
) -> Result<Added, String> {
    let path = workbench::typed_path(&path, &std::env::var("HOME").unwrap_or_default());
    let at = checkouts::location(&path)?;
    if at.host == workbench::Host::Local && !Path::new(&at.path).is_dir() {
        return Err(format!("{path} is not a folder"));
    }
    let writer = match writer.as_deref() {
        None | Some("") | Some("none") => None,
        Some(id) => Some(
            accounts::Agent::parse(id)
                .filter(|agent| agent.writes_wiki())
                .ok_or_else(|| format!("unknown writer {id}"))?
                .id()
                .to_owned(),
        ),
    };
    // Already here, perhaps by another path to the same folder: nothing to
    // add, and its threads go on. It is started when it was not running.
    let asked = at.key();
    if writer.is_none() {
        if let Some(added) = reopen(&app, &asked)? {
            return Ok(added);
        }
    }
    let at = tauri::async_runtime::spawn_blocking(move || {
        workbench::project_folder(&checkouts::exec(), &at)
    })
    .await
    .map_err(|e| e.to_string())??;
    let key = at.key();
    let part = (key != asked).then_some(asked);
    if part.is_some() && writer.is_none() {
        if let Some(added) = reopen(&app, &key)? {
            return Ok(Added { part, ..added });
        }
    }
    let workbench::Project { id, slug: remote } =
        tauri::async_runtime::spawn_blocking(move || workbench::project(&checkouts::exec(), &at))
            .await
            .map_err(|e| e.to_string())?;
    let alike: Vec<RepoConfig> = {
        let state = app.state::<State>();
        let repos = state.repos.lock().map_err(|_| "app state is unavailable")?;
        repos
            .iter()
            .filter(|repo| {
                !workbench::same_checkout(&repo.path, &key)
                    && !id.starts_with("path:")
                    && repo.id.as_deref() == Some(id.as_str())
            })
            .cloned()
            .collect()
    };
    // The whole repository does not join a project saved on a folder of it,
    // which earlier versions made.
    let existing = alike
        .into_iter()
        .find(|repo| !matches!(in_git(&repo.path), Some(workbench::InGit::Part(_))));
    if let Some(mut existing) = existing {
        let listed = {
            let config = existing.clone();
            let probe = key.clone();
            tauri::async_runtime::spawn_blocking(move || {
                checkouts::list(&config)
                    .iter()
                    .any(|c| workbench::same_checkout(&c.key, &probe))
            })
            .await
            .unwrap_or(false)
        };
        if !listed && !existing.clones.contains(&key) {
            existing.clones.push(key.clone());
            let state = app.state::<State>();
            let mut repos = state.repos.lock().map_err(|_| "app state is unavailable")?;
            if let Some(saved) = repos.iter_mut().find(|r| r.path == existing.path) {
                *saved = existing.clone();
            }
            save_repos(&app, &repos);
        }
        let _ = app.emit("codenib://checkouts", &existing.path);
        return Ok(Added {
            project: view(&app.state::<State>(), &existing),
            joined: Some(key),
            part,
        });
    }
    let config = RepoConfig {
        path: key.clone(),
        id: Some(id),
        clones: Vec::new(),
        generate: false,
        writer,
        remote,
    };
    {
        let state = app.state::<State>();
        let mut repos = state.repos.lock().map_err(|_| "app state is unavailable")?;
        repos.retain(|repo| repo.path != key);
        repos.push(config.clone());
        save_repos(&app, &repos);
    }
    // New options take effect on a fresh start.
    stop_backend(&app, &key);
    if is_remote(&key) {
        let stopping = key.clone();
        let _ =
            tauri::async_runtime::spawn_blocking(move || checkouts::stop_remote_service(&stopping))
                .await;
    }
    start_backend(&app, &config)?;
    Ok(Added {
        part,
        ..Added::project(view(&app.state::<State>(), &config))
    })
}

/// The project saved on this checkout, started when it was not running.
fn reopen(app: &AppHandle, key: &str) -> Result<Option<Added>, String> {
    let state = app.state::<State>();
    let saved = {
        let repos = state.repos.lock().map_err(|_| "app state is unavailable")?;
        repos
            .iter()
            .find(|repo| workbench::same_checkout(&repo.path, key))
            .cloned()
    };
    let Some(saved) = saved else { return Ok(None) };
    start_backend(app, &saved)?;
    Ok(Some(Added::project(view(&state, &saved))))
}

/// Have git keep a project's folder, so that agents can work on a copy of it.
#[tauri::command]
async fn start_git(app: AppHandle, path: String) -> Result<RepoView, String> {
    let config = find_repo(&app, &path)?;
    if is_remote(&config.path) {
        return Err("Run `git init` in the folder on its own machine".to_owned());
    }
    let folder = PathBuf::from(&config.path);
    tauri::async_runtime::spawn_blocking(move || {
        let home = PathBuf::from(std::env::var("HOME").unwrap_or_default());
        workbench::start_git(&checkouts::exec(), &folder, &home)
    })
    .await
    .map_err(|e| e.to_string())??;
    Ok(view(&app.state::<State>(), &config))
}

/// Look again which project it is, for one that had no commit and no origin
/// when it was opened: once it has, it can be put on another machine.
#[tauri::command]
async fn identify_repository(app: AppHandle, path: String) -> Result<RepoView, String> {
    let mut config = find_repo(&app, &path)?;
    if config
        .id
        .as_deref()
        .is_some_and(|id| id.starts_with("path:"))
    {
        let at = checkouts::location(&path)?;
        let found = tauri::async_runtime::spawn_blocking(move || {
            workbench::project(&checkouts::exec(), &at)
        })
        .await
        .map_err(|e| e.to_string())?;
        // A host that does not answer gives none either.
        if !found.id.starts_with("path:") {
            config.remote = found.slug;
            config.id = Some(found.id);
            let state = app.state::<State>();
            let mut repos = state.repos.lock().map_err(|_| "app state is unavailable")?;
            if let Some(saved) = repos.iter_mut().find(|r| r.path == path) {
                saved.id = config.id.clone();
                saved.remote = config.remote.clone();
            }
            save_repos(&app, &repos);
        }
    }
    Ok(view(&app.state::<State>(), &config))
}

/// Run threads in another clone of a project, such as one on a host: it gets
/// a service of its own and is listed beside the project.
#[tauri::command]
async fn open_clone(app: AppHandle, repo: String, clone: String) -> Result<RepoView, String> {
    let main = find_repo(&app, &repo)?;
    if let Ok(open) = find_repo(&app, &clone) {
        start_backend(&app, &open)?;
        return Ok(view(&app.state::<State>(), &open));
    }
    if !main.clones.contains(&clone) {
        return Err(format!("{clone} is not a clone of this project"));
    }
    let config = RepoConfig {
        path: clone,
        id: main.id.clone(),
        clones: Vec::new(),
        generate: false,
        writer: None,
        remote: main.remote.clone(),
    };
    {
        let state = app.state::<State>();
        let mut repos = state.repos.lock().map_err(|_| "app state is unavailable")?;
        let after = repos
            .iter()
            .position(|r| r.path == repo)
            .map_or(repos.len(), |at| at + 1);
        repos.insert(after, config.clone());
        save_repos(&app, &repos);
    }
    start_backend(&app, &config)?;
    Ok(view(&app.state::<State>(), &config))
}

/// Build the repository's Wiki on another of its checkouts. Notes, tasks and
/// page edits live in each checkout's `.codenib/`; on the same machine they
/// are copied along (never over the new checkout's own).
#[tauri::command]
async fn set_wiki_source(
    app: AppHandle,
    repo: String,
    checkout: String,
) -> Result<RepoView, String> {
    if repo != checkout && find_repo(&app, &checkout).is_ok() {
        return Err("Threads already run in that clone; remove it from the list first".to_owned());
    }
    let mut config = find_repo(&app, &repo)?;
    if workbench::same_checkout(&checkout, &config.path) {
        return Ok(view(&app.state::<State>(), &config));
    }
    let probe = config.clone();
    let wanted = checkout.clone();
    let known = tauri::async_runtime::spawn_blocking(move || {
        checkouts::list(&probe)
            .iter()
            .any(|c| workbench::same_checkout(&c.key, &wanted) && c.error.is_none())
    })
    .await
    .unwrap_or(false);
    if !known {
        return Err("That checkout is not part of this project, or its host is offline".to_owned());
    }
    // The notes, tasks and page edits go with the Wiki when both checkouts
    // are on one machine; across machines they stay where they are.
    if let (Some(from), Some(to)) = (
        workbench::parse_key(&config.path),
        workbench::parse_key(&checkout),
    ) {
        if from.host == to.host {
            let host = from.host.clone();
            let (from, to) = (from.path, to.path);
            let carried = tauri::async_runtime::spawn_blocking(move || {
                workbench::carry_notes(&checkouts::exec(), &host, &from, &to)
            })
            .await
            .map_err(|e| e.to_string())?;
            if let Err(error) = carried {
                return Err(format!("Could not bring the notes along: {error}"));
            }
        }
    }
    stop_backend(&app, &repo);
    let old = std::mem::replace(&mut config.path, checkout.clone());
    config.clones.retain(|c| *c != checkout);
    if !config.clones.contains(&old) {
        config.clones.push(old.clone());
    }
    {
        let state = app.state::<State>();
        let mut repos = state.repos.lock().map_err(|_| "app state is unavailable")?;
        *repos = replaced(&repos, &old, &config);
        save_repos(&app, &repos);
    }
    start_backend(&app, &config)?;
    Ok(view(&app.state::<State>(), &config))
}

#[tauri::command]
async fn remove_repository(app: AppHandle, path: String) -> Result<(), String> {
    stop_backend(&app, &path);
    if is_remote(&path) {
        let stopping = path.clone();
        let _ =
            tauri::async_runtime::spawn_blocking(move || checkouts::stop_remote_service(&stopping))
                .await;
    }
    let state = app.state::<State>();
    let mut repos = state.repos.lock().map_err(|_| "app state is unavailable")?;
    repos.retain(|repo| repo.path != path);
    save_repos(&app, &repos);
    Ok(())
}

/// The repositories with `config` in the place of the one at `old`, and only
/// there: it may have been open on its own.
fn replaced(repos: &[RepoConfig], old: &str, config: &RepoConfig) -> Vec<RepoConfig> {
    let at = repos.iter().position(|repo| repo.path == old);
    let mut all = Vec::with_capacity(repos.len() + 1);
    for (n, repo) in repos.iter().enumerate() {
        if Some(n) == at {
            all.push(config.clone());
        } else if repo.path != old && repo.path != config.path {
            all.push(repo.clone());
        }
    }
    if at.is_none() {
        all.push(config.clone());
    }
    all
}

/// The repositories with those at `paths` in that order, in the places these
/// had. One that is not named stays where it is: it may have come since.
fn arranged(repos: &[RepoConfig], paths: &[String]) -> Vec<RepoConfig> {
    let place = |repo: &RepoConfig| paths.iter().position(|path| *path == repo.path);
    let mut named: Vec<&RepoConfig> = repos.iter().filter(|r| place(r).is_some()).collect();
    named.sort_by_key(|repo| place(repo));
    let mut named = named.into_iter();
    repos
        .iter()
        .map(|repo| place(repo).and_then(|_| named.next()).unwrap_or(repo))
        .cloned()
        .collect()
}

/// Keep the order the person gave their projects. Not async, so that one move
/// after another is kept in that order.
#[tauri::command]
fn arrange_repositories(app: AppHandle, paths: Vec<String>) -> Result<(), String> {
    let state = app.state::<State>();
    let mut repos = state.repos.lock().map_err(|_| "app state is unavailable")?;
    *repos = arranged(&repos, &paths);
    save_repos(&app, &repos);
    Ok(())
}

/// Open a repository's service, or reconnect to a host's after a drop.
#[tauri::command]
async fn start_repository(app: AppHandle, path: String) -> Result<RepoView, String> {
    let config = find_repo(&app, &path)?;
    start_backend(&app, &config)?;
    Ok(view(&app.state::<State>(), &config))
}

#[tauri::command]
async fn restart_repository(app: AppHandle, path: String) -> Result<RepoView, String> {
    let config = find_repo(&app, &path)?;
    stop_backend(&app, &path);
    if is_remote(&path) {
        let stopping = path.clone();
        let _ =
            tauri::async_runtime::spawn_blocking(move || checkouts::stop_remote_service(&stopping))
                .await;
    }
    start_backend(&app, &config)?;
    Ok(view(&app.state::<State>(), &config))
}

/// Connections to the services stay open between requests: to a host each new
/// one is a channel through SSH, a round trip before anything is asked.
fn read_agent() -> &'static ureq::Agent {
    static AGENT: std::sync::OnceLock<ureq::Agent> = std::sync::OnceLock::new();
    AGENT.get_or_init(|| {
        ureq::AgentBuilder::new()
            .timeout(READ_TIMEOUT)
            .max_idle_connections(64)
            .max_idle_connections_per_host(READS_AT_ONCE)
            .build()
    })
}

/// Forward one request to a repository's service and return its JSON.
#[tauri::command]
async fn api(
    app: AppHandle,
    repo: String,
    method: String,
    path: String,
    body: Option<Value>,
) -> Result<Value, String> {
    if !forwardable(&path) {
        return Err(format!("not a CodeNib API path: {path}"));
    }
    let method = method.to_ascii_uppercase();
    if !matches!(method.as_str(), "GET" | "POST" | "PUT" | "PATCH" | "DELETE") {
        return Err(format!("unsupported method {method}"));
    }
    let (port, session) = {
        let state = app.state::<State>();
        let backends = state
            .backends
            .lock()
            .map_err(|_| "app state is unavailable")?;
        match backends.get(&repo) {
            Some(backend) if backend.status == Status::Ready => {
                (backend.api_port, backend.session.clone())
            }
            Some(backend) if backend.status == Status::Starting => {
                return Err("starting: CodeNib is still opening this project".to_owned())
            }
            _ => return Err("stopped: this project is not open".to_owned()),
        }
    };
    let url = format!("http://127.0.0.1:{port}{path}");
    let reads = reads_of(&app.state::<State>().reads, &repo);
    forward(reads, method, url, session, body).await
}

/// The project's own turnstile for reads.
fn reads_of(all: &Mutex<HashMap<String, Arc<Semaphore>>>, repo: &str) -> Arc<Semaphore> {
    all.lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
        .entry(repo.to_owned())
        .or_insert_with(|| Arc::new(Semaphore::new(READS_AT_ONCE)))
        .clone()
}

async fn forward(
    reads: Arc<Semaphore>,
    method: String,
    url: String,
    session: String,
    body: Option<Value>,
) -> Result<Value, String> {
    let read = method == "GET";
    // A change never waits behind reads.
    let turn = if read {
        Some(reads.acquire_owned().await.map_err(|e| e.to_string())?)
    } else {
        None
    };
    tauri::async_runtime::spawn_blocking(move || {
        let _turn = turn;
        // A kept connection can close as it is used again. A read is then
        // asked anew; a change must not be sent twice, so it has its own.
        let agent = if read {
            read_agent().clone()
        } else {
            ureq::AgentBuilder::new().timeout(API_TIMEOUT).build()
        };
        let request = agent
            .request(&method, &url)
            .set("X-CodeNib-Session", &session)
            .set("Accept", "application/json");
        let response = match body {
            Some(body) => request.send_json(body),
            None => request.call(),
        };
        match response {
            Ok(response) => {
                // `into_string` stops at 10 MB, which a thread on its way to
                // another machine can exceed.
                let mut text = String::new();
                response
                    .into_reader()
                    .take(MAX_ANSWER)
                    .read_to_string(&mut text)
                    .map_err(|e| e.to_string())?;
                if text.trim().is_empty() {
                    return Ok(Value::Null);
                }
                serde_json::from_str(&text).or(Ok(Value::String(text)))
            }
            Err(ureq::Error::Status(code, response)) => {
                let text = response.into_string().unwrap_or_default();
                let detail = serde_json::from_str::<Value>(&text)
                    .ok()
                    .and_then(|value| value.get("detail").cloned())
                    .map(|detail| match detail {
                        Value::String(text) => text,
                        other => other.to_string(),
                    })
                    .unwrap_or(text);
                Err(format!("HTTP {code}: {detail}"))
            }
            Err(error) => Err(format!("CodeNib did not answer: {error}")),
        }
    })
    .await
    .map_err(|error| error.to_string())?
}

/// The coding agents on this Mac: installed, signed in, and how.
#[tauri::command]
async fn agents_status() -> Result<Vec<accounts::AgentStatus>, String> {
    off_the_workers(|| {
        let search = search_path();
        let search = &search;
        thread::scope(|scope| {
            accounts::Agent::ALL
                .map(|agent| scope.spawn(move || accounts::status(agent, search)))
                .into_iter()
                .filter_map(|asked| asked.join().ok())
                .collect()
        })
    })
    .await
}

/// Work that waits on a program, a file or the network, away from the few
/// threads that carry every answer to the window.
async fn off_the_workers<T: Send + 'static>(
    work: impl FnOnce() -> T + Send + 'static,
) -> Result<T, String> {
    tauri::async_runtime::spawn_blocking(work)
        .await
        .map_err(|e| e.to_string())
}

fn agent(id: &str) -> Result<accounts::Agent, String> {
    accounts::Agent::parse(id).ok_or_else(|| format!("unknown agent {id}"))
}

/// Open Terminal on the agent's own sign-in command.
#[tauri::command]
async fn agent_sign_in(id: String) -> Result<(), String> {
    accounts::sign_in(agent(&id)?, &search_path())
}

/// Open Terminal on the command that installs the agent.
#[tauri::command]
async fn agent_install(id: String) -> Result<(), String> {
    accounts::install(agent(&id)?, &search_path())
}

fn usage_file(app: &AppHandle) -> Result<PathBuf, String> {
    app.path()
        .app_config_dir()
        .map(|folder| folder.join("usage.json"))
        .map_err(|_| "CodeNib has no folder for its settings".to_owned())
}

/// The opt-in usage log: on or off, where it is, how many days it holds.
#[tauri::command]
fn usage_status(app: AppHandle) -> Result<usage::Status, String> {
    Ok(usage::status(&usage_file(&app)?))
}

#[tauri::command]
fn usage_set(app: AppHandle, enabled: bool, day: String) -> Result<usage::Status, String> {
    usage::set(&usage_file(&app)?, enabled, &day)
}

#[tauri::command]
fn usage_record(app: AppHandle, day: String, event: String) -> Result<(), String> {
    usage::record(&usage_file(&app)?, &day, &event)
}

#[tauri::command]
fn usage_clear(app: AppHandle) -> Result<usage::Status, String> {
    usage::clear(&usage_file(&app)?)
}

/// Show the log's file in Finder, to attach it somewhere.
#[tauri::command]
fn usage_reveal(app: AppHandle) -> Result<(), String> {
    let file = usage_file(&app)?;
    if !file.is_file() {
        return Err("The usage log is empty: nothing has been recorded yet".to_owned());
    }
    Command::new("open")
        .arg("-R")
        .arg(&file)
        .spawn()
        .map(|_| ())
        .map_err(|error| error.to_string())
}

#[tauri::command]
async fn github_status(app: AppHandle) -> Result<github::Status, String> {
    off_the_workers(move || github::status(&app.state::<State>().github, &search_path())).await
}

/// Sign in with a token the person pasted; it is kept in the keychain.
#[tauri::command]
async fn github_use_token(app: AppHandle, token: String) -> Result<github::Status, String> {
    let token = token.trim().to_owned();
    if token.is_empty() || token.chars().any(char::is_whitespace) {
        return Err("Paste the whole token, without spaces".to_owned());
    }
    off_the_workers(move || {
        github::whoami(&token)?;
        github::save_token(&token)?;
        let state = app.state::<State>();
        state.github.forget();
        Ok(github::status(&state.github, &search_path()))
    })
    .await?
}

/// Forget the token CodeNib saved. Other sign-ins (gh, git) stay as they are.
#[tauri::command]
async fn github_sign_out(app: AppHandle) -> Result<github::Status, String> {
    off_the_workers(move || {
        github::delete_token();
        let state = app.state::<State>();
        state.github.forget();
        github::status(&state.github, &search_path())
    })
    .await
}

#[tauri::command]
async fn github_device_start(app: AppHandle) -> Result<github::DeviceCode, String> {
    let code = tauri::async_runtime::spawn_blocking(github::device_start)
        .await
        .map_err(|e| e.to_string())??;
    app.state::<State>()
        .device_cancel
        .store(false, Ordering::SeqCst);
    let _ = open_external(code.verification_uri.clone());
    Ok(code)
}

/// Wait until the person approves the code on github.com.
#[tauri::command]
async fn github_device_wait(
    app: AppHandle,
    code: github::DeviceCode,
) -> Result<github::Status, String> {
    let device = code;
    let waiting = app.clone();
    let token = tauri::async_runtime::spawn_blocking(move || {
        github::device_wait(&device, || {
            waiting
                .state::<State>()
                .device_cancel
                .load(Ordering::SeqCst)
        })
    })
    .await
    .map_err(|e| e.to_string())??;
    github::save_token(&token)?;
    let state = app.state::<State>();
    state.github.forget();
    Ok(github::status(&state.github, &search_path()))
}

#[tauri::command]
fn github_device_cancel(app: AppHandle) {
    app.state::<State>()
        .device_cancel
        .store(true, Ordering::SeqCst);
}

/// The signed-in person's repositories, most recently pushed first.
#[tauri::command]
async fn github_repositories(app: AppHandle) -> Result<Vec<github::Repository>, String> {
    let (token, _) = app
        .state::<State>()
        .github
        .token(&search_path())
        .ok_or("Sign in to GitHub to list your repositories")?;
    tauri::async_runtime::spawn_blocking(move || github::repositories(&token))
        .await
        .map_err(|e| e.to_string())?
}

#[derive(Serialize)]
struct Lookup {
    repository: github::Repository,
    /// Where it will be cloned, or the folder that already holds it.
    destination: String,
    /// True when that folder already holds this repository.
    present: bool,
}

/// What a pasted name or address refers to on GitHub.
#[tauri::command]
async fn github_lookup(app: AppHandle, input: String) -> Result<Lookup, String> {
    let slug = github::parse_slug(&input)
        .ok_or("Enter a GitHub repository as owner/repo or its github.com address")?;
    let token = app
        .state::<State>()
        .github
        .token(&search_path())
        .map(|(t, _)| t);
    let repository =
        tauri::async_runtime::spawn_blocking(move || github::lookup(&slug, token.as_deref()))
            .await
            .map_err(|e| e.to_string())??;
    let destination = github::clone_destination(&repository.full_name)?;
    Ok(Lookup {
        present: destination.join(".git").is_dir(),
        destination: destination.display().to_string(),
        repository,
    })
}

#[derive(Clone, Serialize)]
struct CloneProgress {
    slug: String,
    line: String,
}

/// Clone a GitHub repository into ~/CodeNib/<owner>/<repo>; its folder.
#[tauri::command]
async fn clone_repository(app: AppHandle, input: String) -> Result<String, String> {
    let slug = github::parse_slug(&input)
        .ok_or("Enter a GitHub repository as owner/repo or its github.com address")?;
    let search = search_path();
    let token = app.state::<State>().github.token(&search).map(|(t, _)| t);
    let destination = github::clone_destination(&slug)?;
    let target = destination.clone();
    let events = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        github::clone(&slug, &target, token.as_deref(), &search, |line| {
            let _ = events.emit(
                "codenib://clone",
                CloneProgress {
                    slug: slug.clone(),
                    line,
                },
            );
        })
    })
    .await
    .map_err(|e| e.to_string())??;
    Ok(destination.display().to_string())
}

/// What a report of a problem says about this copy of the app.
#[derive(Serialize)]
struct About {
    version: String,
    system: String,
    last_error: Option<String>,
}

/// Where an error of the app process is written down, for the next start.
fn error_file() -> Option<PathBuf> {
    Some(log_file("")?.with_file_name("last-error.txt"))
}

/// Keep what an error in the app process says, as the window may go with it.
fn keep_errors(file: PathBuf) {
    let usual = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |panic| {
        if let Some(folder) = file.parent() {
            let _ = std::fs::create_dir_all(folder);
        }
        let _ = std::fs::write(&file, loggable(&panic.to_string()));
        usual(panic);
    }));
}

/// The error kept, told once.
fn take_error(file: &Path) -> Option<String> {
    let said = std::fs::read_to_string(file).ok()?;
    let _ = std::fs::remove_file(file);
    Some(said.trim().to_owned()).filter(|said| !said.is_empty())
}

#[tauri::command]
fn about_app(app: AppHandle) -> About {
    let system = Command::new("/usr/bin/sw_vers")
        .arg("-productVersion")
        .output()
        .map(|done| String::from_utf8_lossy(&done.stdout).trim().to_owned())
        .unwrap_or_default();
    About {
        version: app.package_info().version.to_string(),
        system,
        last_error: error_file().and_then(|file| take_error(&file)),
    }
}

/// A newer version of the app, and whether this copy can take it by itself.
#[derive(Serialize)]
struct NewVersion {
    #[serde(flatten)]
    found: update::Found,
    installs: bool,
}

/// This copy and its developer, where it is one that can be replaced.
fn replaceable() -> Option<(PathBuf, String)> {
    let app = update::running_app()?;
    let team = update::team_of(&app)?;
    Some((app, team))
}

#[tauri::command]
async fn update_check(app: AppHandle) -> Result<Option<NewVersion>, String> {
    let current = app.package_info().version.to_string();
    tauri::async_runtime::spawn_blocking(move || {
        let installs = replaceable().is_some();
        let found = update::check(&current, !installs)?;
        Ok(found.map(|found| NewVersion { found, installs }))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Download the new version and leave it beside the app, checked.
#[tauri::command]
async fn update_prepare(app: AppHandle) -> Result<(), String> {
    let current = app.package_info().version.to_string();
    tauri::async_runtime::spawn_blocking(move || {
        let (place, team) = replaceable().ok_or("this copy cannot update itself")?;
        let found = update::check(&current, false)?.ok_or("CodeNib is up to date")?;
        update::prepare(&found, &place, &team)
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Quit, and open the version that waits.
#[tauri::command]
fn update_restart(app: AppHandle) -> Result<(), String> {
    let place = update::running_app().ok_or("this copy cannot update itself")?;
    update::take_over(&place)?;
    app.exit(0);
    Ok(())
}

/// Open a web address in the person's browser, never inside the app.
#[tauri::command]
fn open_external(url: String) -> Result<(), String> {
    if !(url.starts_with("https://") || url.starts_with("http://")) {
        return Err("only web addresses open in the browser".to_owned());
    }
    Command::new("open")
        .arg(&url)
        .spawn()
        .map(|_| ())
        .map_err(|error| error.to_string())
}

/// Show a repository folder in Finder.
#[tauri::command]
fn show_in_finder(path: String) -> Result<(), String> {
    if !Path::new(&path).is_dir() {
        return Err(format!("{path} is not a folder"));
    }
    Command::new("open")
        .arg(&path)
        .spawn()
        .map(|_| ())
        .map_err(|error| error.to_string())
}

/// Learn the identity of repositories saved before identities were kept, or
/// when an SSH name in an origin was still taken for a server's.
fn fill_identities(app: AppHandle) {
    thread::spawn(move || {
        let asked: Vec<(String, Option<String>)> = app
            .state::<State>()
            .repos
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .iter()
            .filter(|r| r.id.as_deref().is_none_or(workbench::may_be_alias))
            .map(|r| (r.path.clone(), r.id.clone()))
            .collect();
        let exec = checkouts::exec();
        let found: Vec<(String, workbench::Project)> = asked
            .into_iter()
            .filter_map(|(key, known)| {
                let at = workbench::parse_key(&key)?;
                let found = workbench::project(&exec, &at);
                // A host that is offline now gives no identity; try next launch.
                let told = match (&known, found.id.split_once(':')) {
                    // What was known holds until an origin says otherwise.
                    (Some(known), kind) => kind.is_none() && *known != found.id,
                    (None, Some(("path", _))) => at.host == workbench::Host::Local,
                    (None, _) => true,
                };
                told.then_some((key, found))
            })
            .collect();
        if found.is_empty() {
            return;
        }
        {
            let state = app.state::<State>();
            let mut repos = state.repos.lock().unwrap_or_else(|e| e.into_inner());
            for (key, found) in &found {
                if let Some(repo) = repos.iter_mut().find(|r| r.path == *key) {
                    repo.id = Some(found.id.clone());
                    repo.remote = found.slug.clone().or(repo.remote.take());
                }
            }
            save_repos(&app, &repos);
        }
        // The window may have listed them by what was known before.
        for (key, _) in found {
            let _ = app.emit("codenib://projects", key);
        }
    });
}

/// Menu items the window acts on, sent to it as `codenib://menu` events.
const MENU_ACTIONS: [&str; 27] = [
    "add-repository",
    "open-from-github",
    "new-task",
    "search",
    "find-file",
    "inbox",
    "go-back",
    "go-forward",
    "previous-task",
    "next-task",
    "pin-task",
    "archive-task",
    "tag-task",
    "rename-task",
    "toggle-sidebar",
    "toggle-task-pane",
    "zoom-in",
    "zoom-out",
    "zoom-reset",
    "typewriter",
    "find",
    "find-next",
    "find-previous",
    "find-selection",
    "shortcuts",
    "check-updates",
    "report-problem",
];

/// The default menu with the ways to add a repository at the top of File,
/// where a Mac app keeps them (the sidebar's buttons sit below its pages).
fn add_repository_menu(app: &AppHandle) -> tauri::Result<()> {
    use tauri::menu::{Menu, MenuItem, PredefinedMenuItem, Submenu};
    let menu = Menu::default(app)?;
    let item =
        |id: &str, text: &str, keys: &str| MenuItem::with_id(app, id, text, true, Some(keys));
    let new_task = item("new-task", "New Task…", "CmdOrCtrl+N")?;
    let add = MenuItem::with_id(
        app,
        "add-repository",
        "Add a Project…",
        true,
        Some("CmdOrCtrl+O"),
    )?;
    let github = MenuItem::with_id(
        app,
        "open-from-github",
        "Open from GitHub…",
        true,
        Some("CmdOrCtrl+Shift+O"),
    )?;
    let separator = PredefinedMenuItem::separator(app)?;
    let file = menu
        .items()?
        .into_iter()
        .filter_map(|item| item.as_submenu().cloned())
        .find(|submenu| submenu.text().is_ok_and(|text| text == "File"));
    match file {
        Some(file) => file.prepend_items(&[&new_task, &add, &github, &separator])?,
        None => {
            let file = Submenu::with_items(app, "File", true, &[&new_task, &add, &github])?;
            menu.insert(&file, 1)?;
        }
    }
    // Go: the ways around the app, with the keys the window also takes.
    let go = Submenu::with_items(
        app,
        "Go",
        true,
        &[
            &item("search", "Search…", "CmdOrCtrl+K")?,
            &item("find-file", "Find a File…", "CmdOrCtrl+P")?,
            &item("inbox", "Board", "CmdOrCtrl+I")?,
            &PredefinedMenuItem::separator(app)?,
            &item("go-back", "Back", "CmdOrCtrl+[")?,
            &item("go-forward", "Forward", "CmdOrCtrl+]")?,
            &PredefinedMenuItem::separator(app)?,
            &item("previous-task", "Previous Task", "Alt+CmdOrCtrl+Up")?,
            &item("next-task", "Next Task", "Alt+CmdOrCtrl+Down")?,
            &PredefinedMenuItem::separator(app)?,
            &MenuItem::with_id(app, "pin-task", "Pin or Unpin Task", true, None::<&str>)?,
            &MenuItem::with_id(app, "rename-task", "Rename Task…", true, None::<&str>)?,
            &MenuItem::with_id(app, "tag-task", "Tag Task…", true, None::<&str>)?,
            &MenuItem::with_id(app, "archive-task", "Archive Task", true, None::<&str>)?,
        ],
    )?;
    let submenus: Vec<Submenu<_>> = menu
        .items()?
        .into_iter()
        .filter_map(|item| item.as_submenu().cloned())
        .collect();
    let named = |name: &str| {
        submenus
            .iter()
            .find(|submenu| submenu.text().is_ok_and(|text| text == name))
            .cloned()
    };
    // View: the window's own keys for text size, listed as
    // an editor lists them.
    let view_items = [
        item("toggle-sidebar", "Toggle Sidebar", "CmdOrCtrl+\\")?,
        item("toggle-task-pane", "Toggle Task Pane", "Alt+CmdOrCtrl+\\")?,
        item("zoom-in", "Zoom In", "CmdOrCtrl+=")?,
        item("zoom-out", "Zoom Out", "CmdOrCtrl+-")?,
        item("zoom-reset", "Actual Size", "CmdOrCtrl+0")?,
        MenuItem::with_id(
            app,
            "typewriter",
            "Typewriter Scrolling",
            true,
            None::<&str>,
        )?,
    ];
    let line = PredefinedMenuItem::separator(app)?;
    let line2 = PredefinedMenuItem::separator(app)?;
    let line3 = PredefinedMenuItem::separator(app)?;
    let ordered: [&dyn tauri::menu::IsMenuItem<_>; 9] = [
        &view_items[0],
        &view_items[1],
        &line,
        &view_items[2],
        &view_items[3],
        &view_items[4],
        &line2,
        &view_items[5],
        &line3,
    ];
    match named("View") {
        Some(view) => view.prepend_items(&ordered)?,
        None => menu.append(&Submenu::with_items(app, "View", true, &ordered[..8])?)?,
    }
    let at = submenus
        .iter()
        .position(|submenu| submenu.text().is_ok_and(|text| text == "View"))
        .map_or(submenus.len(), |i| i + 1);
    menu.insert(&go, at)?;
    // Edit: find in the open view, with the keys an editor uses.
    let find_items = [
        item("find", "Find…", "CmdOrCtrl+F")?,
        item("find-next", "Find Next", "CmdOrCtrl+G")?,
        item("find-previous", "Find Previous", "CmdOrCtrl+Shift+G")?,
        item("find-selection", "Use Selection for Find", "CmdOrCtrl+E")?,
    ];
    if let Some(edit) = named("Edit") {
        edit.append(&PredefinedMenuItem::separator(app)?)?;
        for find in &find_items {
            edit.append(find)?;
        }
    }
    // The app's own menu comes first; there a Mac app keeps this.
    if let Some(own) = submenus.first() {
        let updates = MenuItem::with_id(
            app,
            "check-updates",
            "Check for Updates…",
            true,
            None::<&str>,
        )?;
        own.insert(&updates, 1)?;
    }
    let shortcuts = item("shortcuts", "Keyboard Shortcuts", "CmdOrCtrl+/")?;
    let report = MenuItem::with_id(
        app,
        "report-problem",
        "Report a Problem…",
        true,
        None::<&str>,
    )?;
    match named("Help") {
        Some(help) => help.prepend_items(&[&shortcuts, &report])?,
        None => menu.append(&Submenu::with_items(
            app,
            "Help",
            true,
            &[&shortcuts, &report],
        )?)?,
    }
    app.set_menu(menu)?;
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    launched("the app started");
    if let Some(file) = error_file() {
        keep_errors(file);
    }
    // The terminal's PATH can take seconds to answer (version managers in
    // .zshrc): ask while the window loads, not once it wants the repository.
    std::thread::spawn(|| {
        search_path();
        launched("the terminal's PATH is known");
    });
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(State::default())
        .setup(|app| {
            let repos = load_repos(app.handle());
            let saved = repos.clone();
            *app.state::<State>()
                .repos
                .lock()
                .unwrap_or_else(|e| e.into_inner()) = repos;
            *app.state::<State>()
                .hosts
                .lock()
                .unwrap_or_else(|e| e.into_inner()) = checkouts::load_hosts(app.handle());
            fill_identities(app.handle().clone());
            sweep_orphaned_services(app.handle());
            start_first(app.handle(), &saved);
            outside::listen(app.handle().clone());
            launched("the window is being made");
            if let Err(error) = add_repository_menu(app.handle()) {
                eprintln!("CodeNib: could not add the File menu items: {error}");
            }
            Ok(())
        })
        .on_menu_event(|app, event| {
            let id = event.id().as_ref();
            if MENU_ACTIONS.contains(&id) {
                let _ = app.emit("codenib://menu", id);
            }
        })
        .invoke_handler(tauri::generate_handler![
            about_app,
            update_check,
            update_prepare,
            update_restart,
            set_zoom,
            setup_status,
            launch_repository,
            shows_repository,
            repositories,
            outside::open_home,
            pick_folder,
            add_repository,
            identify_repository,
            start_git,
            remove_repository,
            arrange_repositories,
            start_repository,
            restart_repository,
            api,
            open_external,
            show_in_finder,
            agents_status,
            agent_sign_in,
            agent_install,
            github_status,
            github_use_token,
            github_sign_out,
            github_device_start,
            github_device_wait,
            github_device_cancel,
            github_repositories,
            github_lookup,
            clone_repository,
            set_wiki_source,
            open_clone,
            checkouts::checkouts,
            checkouts::checkout_changes,
            checkouts::fetch_checkout,
            checkouts::add_worktree,
            checkouts::remove_worktree,
            checkouts::open_terminal,
            checkouts::open_in_herdr,
            checkouts::hosts,
            checkouts::probe_host,
            checkouts::host_folders,
            checkouts::add_host,
            checkouts::remove_host,
            checkouts::install_on_host,
            checkouts::install_codenib_on_host,
            checkouts::list_host_folders,
            checkouts::agent_on_host,
            checkouts::place_project,
            checkouts::stop_placing,
            usage_status,
            usage_set,
            usage_record,
            usage_clear,
            usage_reveal
        ])
        .build(tauri::generate_context!())
        .expect("CodeNib could not start")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                // Wikis on hosts keep running there; only their tunnels close.
                let (children, tunnels): (Vec<Child>, Vec<Child>) = app
                    .state::<State>()
                    .backends
                    .lock()
                    .map(|mut backends| {
                        let mut children = Vec::new();
                        let mut tunnels = Vec::new();
                        for (_, mut backend) in backends.drain() {
                            children.extend(backend.child.take());
                            tunnels.extend(backend.tunnel.take());
                        }
                        (children, tunnels)
                    })
                    .unwrap_or_default();
                for mut tunnel in tunnels {
                    let _ = tunnel.kill();
                    let _ = tunnel.wait();
                }
                for child in children {
                    stop(child);
                }
            }
        });
}

// Entry points for tests/live.rs, which runs against the real GitHub.
#[doc(hidden)]
pub fn github_session() -> github::Session {
    github::Session::default()
}

#[doc(hidden)]
pub fn github_status_for_test(session: &github::Session, search: &str) -> github::Status {
    github::status(session, search)
}

#[doc(hidden)]
pub fn github_lookup_for_test(input: &str, token: Option<&str>) -> Result<(String, bool), String> {
    let slug = github::parse_slug(input).ok_or("not a repository")?;
    github::lookup(&slug, token).map(|r| (r.full_name, r.private))
}

#[doc(hidden)]
pub fn clone_for_test(
    slug: &str,
    destination: &Path,
    token: Option<&str>,
    search: &str,
    progress: impl FnMut(String),
) -> Result<(), String> {
    github::clone(slug, destination, token, search, progress)
}

#[doc(hidden)]
pub fn agents_for_test(search: &str) -> Vec<String> {
    accounts::Agent::ALL
        .into_iter()
        .map(|agent| {
            let s = accounts::status(agent, search);
            format!(
                "{}: installed={} signed_in={} detail={:?}",
                s.name, s.installed, s.signed_in, s.detail
            )
        })
        .collect()
}

#[doc(hidden)]
pub fn github_token_for_test(session: &github::Session, search: &str) -> Option<String> {
    session.token(search).map(|(token, _)| token)
}

#[doc(hidden)]
pub fn github_repositories_for_test(token: &str) -> Result<Vec<(String, bool)>, String> {
    github::repositories(token)
        .map(|list| list.into_iter().map(|r| (r.full_name, r.private)).collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// One project stops answering while the window keeps asking it: a message
    /// to another, and a change to the same one, still go out at once.
    #[test]
    fn a_silent_project_holds_no_other() {
        use std::io::Write;
        let silent = TcpListener::bind("127.0.0.1:0").unwrap();
        let answers = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = |l: &TcpListener| format!("http://{}/api/x", l.local_addr().unwrap());
        let (quiet, well) = (url(&silent), url(&answers));
        thread::spawn(move || {
            for stream in answers.incoming() {
                let mut stream = stream.unwrap();
                let _ = stream.read(&mut [0; 4096]);
                let _ = stream.write_all(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}",
                );
            }
        });
        let all = Mutex::new(HashMap::new());
        let ask = |repo: &str, method: &str, url: &str| {
            forward(
                reads_of(&all, repo),
                method.to_owned(),
                url.to_owned(),
                String::new(),
                None,
            )
        };
        // More than the pool of threads holds.
        let stuck: Vec<_> = (0..700)
            .map(|_| tauri::async_runtime::spawn(ask("a", "GET", &quiet)))
            .collect();
        thread::sleep(Duration::from_millis(500));
        for (repo, method) in [("b", "GET"), ("b", "POST"), ("a", "POST")] {
            let (told, answer) = std::sync::mpsc::channel();
            let asked = ask(repo, method, &well);
            tauri::async_runtime::spawn(async move { told.send(asked.await) });
            let answer = answer.recv_timeout(Duration::from_secs(5));
            assert!(
                matches!(answer, Ok(Ok(_))),
                "{method} to {repo}: {answer:?}"
            );
        }
        for one in &stuck {
            one.abort();
        }
        drop(silent);
    }

    #[test]
    fn launch_starts_the_repository_last_shown() {
        let repos: Vec<RepoConfig> =
            serde_json::from_str(r#"[{"path": "/a"}, {"path": "/b"}, {"path": "box:/srv/c"}]"#)
                .unwrap();
        let first = |asked: Option<&str>, shown: Option<&str>| {
            first_to_start(&repos, asked.map(str::to_owned), shown.map(str::to_owned))
                .map(|repo| repo.path)
        };
        assert_eq!(first(None, Some("/b")).as_deref(), Some("/b"));
        assert_eq!(first(Some("/a"), Some("/b")).as_deref(), Some("/a"));
        assert_eq!(first(None, None), None);
        // Removed since, or on a host.
        assert_eq!(first(None, Some("/gone")), None);
        assert!(is_remote("box:/srv/c"));
        assert_eq!(first(None, Some("box:/srv/c")), None);
    }

    #[test]
    fn projects_stand_in_the_order_they_were_given() {
        let repos: Vec<RepoConfig> = serde_json::from_str(
            r#"[{"path": "/a"}, {"path": "/home"}, {"path": "/b"}, {"path": "box:/c"}]"#,
        )
        .unwrap();
        let order = |paths: &[&str]| {
            let paths: Vec<String> = paths.iter().map(|path| (*path).to_owned()).collect();
            arranged(&repos, &paths)
                .into_iter()
                .map(|repo| repo.path)
                .collect::<Vec<_>>()
        };
        assert_eq!(
            order(&["box:/c", "/a", "/b"]),
            ["box:/c", "/home", "/a", "/b"]
        );
        // One removed since, one named twice, and none at all.
        assert_eq!(
            order(&["/b", "/gone", "/a"]),
            ["/b", "/home", "/a", "box:/c"]
        );
        assert_eq!(order(&["/b", "/a", "/b"]), ["/b", "/home", "/a", "box:/c"]);
        assert_eq!(order(&[]), ["/a", "/home", "/b", "box:/c"]);

        // One whose Wiki is built from another checkout keeps its place.
        let swap_in = |repos: &[RepoConfig], old: &str, new: &str| {
            let config = serde_json::from_value(serde_json::json!({ "path": new })).unwrap();
            replaced(repos, old, &config)
                .into_iter()
                .map(|repo| repo.path)
                .collect::<Vec<_>>()
        };
        let swap = |old: &str, new: &str| swap_in(&repos, old, new);
        assert_eq!(swap("/a", "/a2"), ["/a2", "/home", "/b", "box:/c"]);
        // Opened twice at once: the old place is not left behind.
        let twice = [&repos[..], &repos[..1]].concat();
        assert_eq!(
            swap_in(&twice, "/a", "/a2"),
            ["/a2", "/home", "/b", "box:/c"]
        );
        assert_eq!(swap("/a", "/b"), ["/b", "/home", "box:/c"]);
        assert_eq!(swap("/gone", "/d"), ["/a", "/home", "/b", "box:/c", "/d"]);
    }

    #[test]
    fn an_error_of_the_app_is_told_once_at_the_next_start() {
        let folder = std::env::temp_dir().join(format!("codenib-error-{}", std::process::id()));
        let file = folder.join("last-error.txt");
        assert_eq!(take_error(&file), None);
        keep_errors(file.clone());
        let failed = thread::spawn(|| panic!("no window at ?session=abc")).join();
        let _ = std::panic::take_hook();

        assert!(failed.is_err());
        let said = take_error(&file).unwrap();
        assert!(said.contains("no window at"), "{said}");
        assert!(!said.contains("abc"), "{said}");
        assert_eq!(take_error(&file), None);
        std::fs::remove_dir_all(&folder).unwrap();
    }

    #[test]
    fn reads_the_address_from_the_ready_line() {
        let line = "CodeNib Wiki is ready: http://127.0.0.1:3190/repo?session=abc_DEF-1";
        assert_eq!(
            ready_url(line),
            Some("http://127.0.0.1:3190/repo?session=abc_DEF-1")
        );
        assert_eq!(
            ready_url("CodeNib Wiki is ready: http://localhost:3000/x "),
            Some("http://localhost:3000/x")
        );
    }

    #[test]
    fn ignores_other_lines_and_remote_addresses() {
        assert_eq!(ready_url("Views:"), None);
        assert_eq!(
            ready_url("CodeNib Wiki is ready: https://example.com/repo"),
            None
        );
    }

    #[test]
    fn reads_the_session_key() {
        assert_eq!(
            session_key("http://127.0.0.1:3190/repo?session=abc_DEF-1"),
            Some("abc_DEF-1")
        );
        assert_eq!(
            session_key("http://127.0.0.1:3190/repo?x=1&session=k"),
            Some("k")
        );
        assert_eq!(session_key("http://127.0.0.1:3190/repo"), None);
        assert_eq!(session_key("http://127.0.0.1:3190/repo?session=a b"), None);
    }

    #[test]
    fn forwards_only_codenib_api_paths() {
        assert!(forwardable("/api/repos/requests/wiki/overview"));
        assert!(forwardable("/api/repos/requests/annotations?page=overview"));
        assert!(!forwardable("/repo"));
        assert!(!forwardable("/api/../etc"));
        assert!(!forwardable("http://example.com/api/x"));
        assert!(!forwardable("/api/x y"));
    }

    #[test]
    fn logs_never_keep_the_session_key() {
        assert_eq!(
            loggable("CodeNib Wiki is ready: http://127.0.0.1:3190/repo?session=abc_DEF-1"),
            "CodeNib Wiki is ready: http://127.0.0.1:3190/repo?session=…"
        );
        assert_eq!(loggable("x?session=k&y=1"), "x?session=…&y=1");
        assert_eq!(loggable("Views:"), "Views:");
        let file = log_file("/Users/me/code/my repo").unwrap();
        assert!(file
            .to_string_lossy()
            .contains("Library/Logs/CodeNib/my_repo-"));
    }

    #[test]
    fn a_free_port_can_be_bound() {
        // Another program, or a test beside this one, may take a port before
        // it is bound here: one of a few has to be free still.
        let bound = (0..5).any(|_| {
            let port = free_port().unwrap();
            port > 0 && TcpListener::bind(("127.0.0.1", port)).is_ok()
        });
        assert!(bound);
    }

    #[test]
    fn a_choice_saved_by_an_earlier_version_is_left_behind() {
        let repos: Vec<RepoConfig> =
            serde_json::from_str(r#"[{"path": "/Users/me/code/x", "analysis": false}]"#).unwrap();
        assert_eq!(repos[0].path, "/Users/me/code/x");
        assert!(!repos[0].generate);
    }
}

#[cfg(test)]
mod orphan_tests {
    use super::orphaned_services;

    #[test]
    fn only_lost_services_of_this_app_are_swept() {
        let py = "/Applications/CodeNib.app/Contents/Resources/python/bin/python3.12";
        let ps = format!(
            "  188   101   188 {py} -m codenib wiki /r/linkrot --no-open\n\
             94611     1 94611 {py} -m codenib wiki /r/requests --no-open\n\
             94612 94611 94611 {py} -m uvicorn app\n\
             500     1   500 /usr/bin/python3 -m codenib wiki /r/other\n"
        );
        assert_eq!(orphaned_services(&ps, py), vec![94611]);
    }
}
