//! Putting a project on a machine that does not have it yet.
//!
//! The machine clones it from where it comes from, with the access that
//! machine has itself: no sign-in of this Mac goes there. When it may not
//! read a private project, or cannot reach GitHub, this Mac packs the copy that
//! is here and sends it over the same SSH connection.
//!
//! Either way the project is made in a folder of its own next to the one that
//! was asked for and moved there once it is whole, so one that was cut short
//! is never taken for the project. The script on the machine owns that folder:
//! when its input closes (the person stopped it, or the connection dropped) it
//! stops git and removes the folder. Once the project is whole it waits for a
//! word from this Mac before it moves it, so one that was stopped in its last
//! moment does not turn up either.
//!
//! A project that is not anywhere yet starts here too: an empty folder that git
//! keeps, made in the same way.
//!
//! Plain `git` and `ssh`, like `workbench`, so it is tested on its own.

use std::collections::VecDeque;
use std::io::{Read, Write};
use std::os::fd::AsFd;
use std::os::unix::process::CommandExt;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{channel, Receiver, RecvTimeoutError, Sender};
use std::thread;
use std::time::{Duration, Instant};

use serde::Serialize;

use crate::workbench::{self, quote, Exec, Host, Location};

/// What the script on the machine says to this one starts with this.
const MARK: &str = "@@codenib ";
/// What it says when the project is whole, in the folder next to its own.
const WHOLE: &str = "whole";
/// How long the project's origin may take to say its first word.
const FIRST_WORD: Duration = Duration::from_secs(45);

/// How putting it there ended.
#[derive(Debug, PartialEq, Eq)]
pub enum Placed {
    /// It is in this folder, by its real path.
    There(String),
    /// The machine may not read it where it comes from.
    NoAccess,
    /// The machine cannot reach where it comes from.
    NoNetwork,
    /// The person stopped it.
    Stopped,
}

/// What is there now, where the project should go.
#[derive(Debug, PartialEq, Eq)]
pub enum Spot {
    /// The project itself, by its real path.
    Taken(String),
    /// Nothing: it can be made here (an absolute path).
    Free(String),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Step {
    Connect,
    Receive,
    Unpack,
}

/// How far it is, for the person who waits.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub struct Progress {
    pub step: Step,
    pub percent: Option<u8>,
}

/// What one of git's progress lines means to the person.
fn progress_of(line: &str) -> Option<Progress> {
    let line = line.strip_prefix("remote: ").unwrap_or(line);
    let (what, rest) = line.split_once(':')?;
    let step = match what {
        "Receiving objects" | "Writing objects" => Step::Receive,
        "Resolving deltas" | "Updating files" | "Filtering content" => Step::Unpack,
        "Enumerating objects" | "Counting objects" | "Compressing objects" => Step::Connect,
        _ => return None,
    };
    let percent = (step == Step::Receive)
        .then(|| rest.trim_start().split_once('%')?.0.parse().ok())
        .flatten();
    Some(Progress { step, percent })
}

// ---- Where it goes ----------------------------------------------------------

/// A folder as the person typed it, as a word for the machine's shell.
fn folder_word(typed: &str) -> Result<String, String> {
    let typed = typed.trim();
    let path = typed.trim_end_matches('/');
    let inside = path.strip_prefix("~/").or_else(|| path.strip_prefix('/'));
    let Some(inside) = inside.filter(|inside| !inside.is_empty()) else {
        return Err("Type a folder like ~/code/shop or /srv/shop".to_owned());
    };
    if typed.len() > 4096
        || typed.chars().any(char::is_control)
        || inside
            .split('/')
            .any(|part| matches!(part, "" | "." | ".."))
    {
        return Err("That is not a folder path".to_owned());
    }
    Ok(if path.starts_with('~') {
        format!("\"$HOME\"/{}", quote(inside))
    } else {
        quote(path)
    })
}

fn look_script(folder: &str) -> String {
    format!(
        r#"LC_ALL=C; export LC_ALL
folder={folder}
say() {{ printf '{MARK}%s\n' "$1"; exit 0; }}
command -v git >/dev/null 2>&1 || say 'no-git'
[ -e "$folder" ] || [ -L "$folder" ] || say "free $folder"
cd "$folder" 2>/dev/null || say 'closed'
real=$(pwd -P)
[ "$real" != "$(cd && pwd -P)" ] || say 'home'
[ ! -d .git ] || say "git $real"
[ ! -e .git ] || say 'worktree'
[ -n "$(ls -A)" ] || say "free $real"
top=$(git rev-parse --show-toplevel 2>/dev/null) || say 'full'
if git check-ignore -q . || [ "$top" = "$(cd && pwd -P)" ]; then say 'full'; fi
say "git $top"
"#
    )
}

/// What is in the folder the person wants the project in. `id` is the
/// project's (see `workbench::identity`).
pub fn look(exec: &Exec, host: &Host, typed: &str, id: &str) -> Result<Spot, String> {
    let ran = exec.run(
        host,
        None,
        "sh",
        &["-c", &look_script(&folder_word(typed)?)],
    )?;
    let place = host.label();
    let said = ran.out.lines().find_map(|line| line.strip_prefix(MARK));
    let Some(said) = said else {
        return Err(first_line(&ran.err).unwrap_or_else(|| format!("{place} did not answer")));
    };
    let typed = typed.trim();
    match said.split_once(' ').unwrap_or((said, "")) {
        ("free", path) => Ok(Spot::Free(path.to_owned())),
        ("git", path) => {
            let there = Location {
                host: host.clone(),
                path: path.to_owned(),
            };
            let found = workbench::identity(exec, &there);
            if found == id {
                Ok(Spot::Taken(path.to_owned()))
            } else {
                let what = match found.split_once(':') {
                    Some(("root" | "path", _)) => "another project".to_owned(),
                    _ => format!("another project, {found}"),
                };
                Err(format!(
                    "{typed} on {place} holds {what}. Choose another folder"
                ))
            }
        }
        ("no-git", _) => Err(format!("Git is not installed on {place}")),
        ("home", _) => Err(format!(
            "That is the whole home folder of {place}. Choose a folder inside it"
        )),
        ("worktree", _) => Err(format!(
            "{typed} on {place} is a worktree. Choose the folder it was made from"
        )),
        ("closed", _) => Err(format!(
            "{typed} on {place} is not a folder CodeNib can open"
        )),
        _ => Err(format!(
            "{typed} on {place} has other files in it. Choose another folder"
        )),
    }
}

// ---- Talking with a command while it works -----------------------------------

/// A command whose input stays open and whose lines are read as they come.
struct Talk {
    child: Child,
    input: Option<ChildStdin>,
    /// Its lines; true for those of its output, false for its errors.
    lines: Receiver<(bool, String)>,
    /// The last lines of its errors.
    tail: VecDeque<String>,
}

#[derive(Debug, PartialEq, Eq)]
enum Heard {
    /// It said this, behind [`MARK`].
    Said(String),
    Ended,
    Stopped,
    /// It never got a word out of the project's origin.
    Silent,
}

fn read_lines(mut from: impl Read + Send + 'static, out: bool, to: Sender<(bool, String)>) {
    thread::spawn(move || {
        let mut kept = Vec::new();
        let mut some = [0u8; 4096];
        loop {
            let read = from.read(&mut some).unwrap_or(0);
            for byte in &some[..read] {
                // Git ends a line that it writes over with a return.
                if !matches!(byte, b'\n' | b'\r') {
                    kept.push(*byte);
                    continue;
                }
                let line = String::from_utf8_lossy(&kept).trim().to_owned();
                kept.clear();
                if !line.is_empty() && to.send((out, line)).is_err() {
                    return;
                }
            }
            if read == 0 {
                let line = String::from_utf8_lossy(&kept).trim().to_owned();
                if !line.is_empty() {
                    let _ = to.send((out, line));
                }
                return;
            }
        }
    });
}

impl Talk {
    fn start(command: Command) -> Result<Self, String> {
        Self::into(command, Stdio::piped())
    }

    /// Start one whose output goes to `out`.
    fn into(mut command: Command, out: Stdio) -> Result<Self, String> {
        let mut child = command
            // Of its own, so that all of it can be stopped.
            .process_group(0)
            .stdin(Stdio::piped())
            .stdout(out)
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|error| format!("could not run {:?}: {error}", command.get_program()))?;
        let (to, lines) = channel();
        if let Some(out) = child.stdout.take() {
            read_lines(out, true, to.clone());
        }
        if let Some(err) = child.stderr.take() {
            read_lines(err, false, to);
        }
        Ok(Talk {
            input: child.stdin.take(),
            child,
            lines,
            tail: VecDeque::new(),
        })
    }

    /// Listen until it says something to this Mac, ends or is stopped.
    fn listen(
        &mut self,
        stop: &AtomicBool,
        first_word: Option<Duration>,
        progress: &mut dyn FnMut(Progress),
    ) -> Heard {
        let since = Instant::now();
        let mut waits = first_word;
        let mut gone: Option<Instant> = None;
        loop {
            if stop.load(Ordering::Relaxed) {
                return Heard::Stopped;
            }
            if waits.is_some_and(|limit| since.elapsed() > limit) {
                return Heard::Silent;
            }
            match self.lines.recv_timeout(Duration::from_millis(100)) {
                Ok((true, line)) => {
                    if let Some(said) = line.strip_prefix(MARK) {
                        return Heard::Said(said.to_owned());
                    }
                }
                Ok((false, line)) => {
                    let seen = progress_of(&line);
                    if seen.is_some() || line.starts_with("remote:") {
                        waits = None;
                    }
                    match seen {
                        Some(seen) => progress(seen),
                        None => {
                            self.tail.push_back(line);
                            if self.tail.len() > 12 {
                                self.tail.pop_front();
                            }
                        }
                    }
                }
                Err(RecvTimeoutError::Disconnected) => return Heard::Ended,
                Err(RecvTimeoutError::Timeout) => {
                    // Something it started may keep its output open.
                    if matches!(self.child.try_wait(), Ok(Some(_)))
                        && gone.get_or_insert_with(Instant::now).elapsed() > Duration::from_secs(2)
                    {
                        return Heard::Ended;
                    }
                }
            }
        }
    }

    /// Like [`listen`](Self::listen), and when the project is whole there, say
    /// into `input` that it may be moved to its folder, unless the person
    /// stopped it by now.
    fn until_there(
        &mut self,
        mut input: impl Write,
        stop: &AtomicBool,
        first_word: Option<Duration>,
        progress: &mut dyn FnMut(Progress),
    ) -> Heard {
        let heard = self.listen(stop, first_word, progress);
        if heard != Heard::Said(WHOLE.to_owned()) {
            return heard;
        }
        if stop.load(Ordering::Relaxed) {
            return Heard::Stopped;
        }
        // It ends, and says why, when this does not reach it.
        let _ = input.write_all(b"go\n").and_then(|()| input.flush());
        self.listen(&AtomicBool::new(false), None, progress)
    }

    /// Close its input and wait for it to end: its exit code.
    fn end(&mut self) -> Option<i32> {
        self.input = None;
        let limit = Instant::now() + Duration::from_secs(20);
        loop {
            match self.child.try_wait() {
                Ok(Some(status)) => return status.code(),
                Ok(None) if Instant::now() < limit => thread::sleep(Duration::from_millis(30)),
                _ => {
                    self.kill();
                    return None;
                }
            }
        }
    }

    /// Stop it and everything it started here.
    fn kill(&mut self) {
        // SAFETY: the child leads its own process group (`process_group(0)`)
        // and has not been waited for.
        unsafe { libc::killpg(self.child.id() as libc::pid_t, libc::SIGTERM) };
        let limit = Instant::now() + Duration::from_secs(5);
        while Instant::now() < limit {
            if matches!(self.child.try_wait(), Ok(Some(_))) {
                return;
            }
            thread::sleep(Duration::from_millis(30));
        }
        // SAFETY: as above; it is still running.
        unsafe { libc::killpg(self.child.id() as libc::pid_t, libc::SIGKILL) };
        let _ = self.child.wait();
    }

    fn told(&self) -> String {
        self.tail.iter().cloned().collect::<Vec<_>>().join("\n")
    }
}

impl Drop for Talk {
    fn drop(&mut self) {
        if matches!(self.child.try_wait(), Ok(None)) {
            self.kill();
        }
    }
}

fn first_line(text: &str) -> Option<String> {
    text.lines()
        .map(str::trim)
        .find(|line| !line.is_empty())
        .map(str::to_owned)
}

/// What git or ssh gave as the reason, without git's word for it.
fn reason(told: &str) -> String {
    let line = told
        .lines()
        .rev()
        .find(|line| line.starts_with("fatal: ") || line.starts_with("error: "))
        .or_else(|| told.lines().next_back())
        .unwrap_or("it did not say why");
    line.trim_start_matches("fatal: ")
        .trim_start_matches("error: ")
        .to_owned()
}

// ---- The machine clones it ----------------------------------------------------

/// The addresses to try for a project, by its identity and, for one that is
/// not on GitHub, by the address it has here. None carries a sign-in.
pub fn sources(id: &str, origin: Option<&str>) -> Vec<String> {
    if let Some(slug) = workbench::github_slug(id) {
        // What a machine can read either way depends on how it is set up.
        return vec![
            format!("https://github.com/{slug}.git"),
            format!("git@github.com:{slug}.git"),
        ];
    }
    if ["root:", "path:", "file:"]
        .iter()
        .any(|k| id.starts_with(k))
    {
        return Vec::new();
    }
    origin.and_then(without_sign_in).into_iter().collect()
}

/// An origin's address without a name or a password that https:// carries.
pub fn without_sign_in(url: &str) -> Option<String> {
    let url = url.trim();
    workbench::normalize_remote(url).filter(|id| !id.starts_with("file:"))?;
    let Some((scheme, rest)) = url.split_once("://") else {
        return Some(url.to_owned());
    };
    let (who, path) = rest.split_once('/')?;
    let (name, at) = who.rsplit_once('@').unwrap_or(("", who));
    // Over SSH the name is part of the address, as in git@host.
    let name = name.split(':').next().unwrap_or("");
    Some(if scheme == "ssh" && !name.is_empty() {
        format!("{scheme}://{name}@{at}/{path}")
    } else {
        format!("{scheme}://{at}/{path}")
    })
}

/// What every script here starts with: git says plain things and never asks,
/// and there is a folder that is gone again when the script ends.
fn made_beside(folder: &str) -> String {
    format!(
        r#"LC_ALL=C; GIT_TERMINAL_PROMPT=0; GCM_INTERACTIVE=never; SSH_ASKPASS_REQUIRE=never
export LC_ALL GIT_TERMINAL_PROMPT GCM_INTERACTIVE SSH_ASKPASS_REQUIRE
unset GIT_ASKPASS SSH_ASKPASS
folder={folder}
near=${{folder%/*}}
mkdir -p "$near/" || exit 71
work=$(mktemp -d "$near/.codenib-XXXXXX") || exit 71
trap 'rm -rf "$work" 2>/dev/null || {{ sleep 1; rm -rf "$work"; }}' EXIT
trap 'exit 143' HUP INT TERM
made="$work/${{folder##*/}}"
"#,
        folder = quote(folder)
    )
}

/// Once this Mac says so on descriptor 3, move what was made to where it was
/// asked for, and say where that is.
fn moved_there() -> String {
    format!(
        r#"printf '{MARK}{WHOLE}\n'
read -r _ <&3 || exit 143
cd / || exit 71
if [ -d "$folder" ]; then rmdir "$folder" || exit 72; fi
mv "$made" "$folder" || exit 72
printf '{MARK}there %s\n' "$(cd "$folder" && pwd -P)"
"#
    )
}

fn clone_script(url: &str, folder: &str) -> String {
    format!(
        r#"{start}exec 3<&0
git -c core.askPass= clone --progress --origin origin -- {url} "$made" </dev/null 3<&- &
git=$!
( while read -r _; do :; done <&3; kill "$git" ) >/dev/null 2>&1 &
watch=$!
wait "$git"
how=$?
kill "$watch" 2>/dev/null
wait "$watch" 2>/dev/null
[ "$how" = 0 ] || exit "$how"
{end}"#,
        start = made_beside(folder),
        url = quote(url),
        end = moved_there(),
    )
}

/// Why git could not read the project where it comes from; None when that is
/// not what went wrong.
fn refusal(told: &str) -> Option<Placed> {
    let told = told.to_lowercase();
    let any = |words: &[&str]| words.iter().any(|word| told.contains(word));
    if any(&[
        "could not resolve",
        "could not connect",
        "couldn't connect",
        "failed to connect",
        "connection timed out",
        "connection refused",
        "connection reset",
        "network is unreachable",
        "no route to host",
        "temporary failure in name resolution",
    ]) {
        return Some(Placed::NoNetwork);
    }
    if any(&[
        "could not read username",
        "could not read password",
        "authentication failed",
        "access denied",
        "permission denied (",
        "host key verification failed",
        "repository not found",
        "' not found",
        "returned error: 401",
        "returned error: 403",
        "could not read from remote repository",
    ]) {
        return Some(Placed::NoAccess);
    }
    any(&["unable to access"]).then_some(Placed::NoNetwork)
}

/// Why a script on the machine ended without having put the project there.
fn failed(host: &Host, folder: &str, code: Option<i32>, told: &str) -> String {
    let place = host.label();
    match code {
        Some(71) => format!("{folder} cannot be made on {place}: {}", reason(told)),
        Some(72) => format!("{folder} on {place} has files in it by now. Choose another folder"),
        // SSH's own code: the connection, not what ran over it.
        Some(255) if host.alias().is_some() => reason(told),
        _ => format!("It could not be put on {place}: {}", reason(told)),
    }
}

/// Have the machine clone the project into `folder`, from the first of `urls`
/// that it can read. `env` is given to git on this Mac only.
pub fn clone(
    exec: &Exec,
    host: &Host,
    urls: &[String],
    folder: &str,
    env: &[(&'static str, String)],
    stop: &AtomicBool,
    progress: &mut dyn FnMut(Progress),
) -> Result<Placed, String> {
    let mut refused = Placed::NoNetwork;
    for url in urls {
        progress(Progress {
            step: Step::Connect,
            percent: None,
        });
        let mut command = exec.command(host, None, "sh", &["-c", &clone_script(url, folder)]);
        if *host == Host::Local {
            command.envs(env.iter().cloned());
        }
        let mut talk = Talk::start(command)?;
        let input = talk.input.take().ok_or("could not write to ssh")?;
        let heard = talk.until_there(input, stop, Some(FIRST_WORD), progress);
        let code = talk.end();
        match heard {
            Heard::Said(said) => {
                let path = said.strip_prefix("there ").unwrap_or(folder);
                return Ok(Placed::There(path.to_owned()));
            }
            Heard::Stopped => return Ok(Placed::Stopped),
            Heard::Silent => continue,
            Heard::Ended => {}
        }
        let told = talk.told();
        if matches!(code, Some(71 | 72)) || (code == Some(255) && host.alias().is_some()) {
            return Err(failed(host, folder, code, &told));
        }
        match refusal(&told) {
            Some(Placed::NoAccess) => refused = Placed::NoAccess,
            Some(_) => {}
            None => return Err(failed(host, folder, code, &told)),
        }
    }
    Ok(refused)
}

// ---- A new project --------------------------------------------------------------

/// Its first branch is named as the person's git names one, else `main`, as
/// where projects are published does. Nothing is committed.
fn begin_script(folder: &str) -> String {
    format!(
        r#"{start}branch=$(git config --get init.defaultBranch || echo main)
git -c init.defaultBranch="$branch" init -q "$made" >&2 || exit 1
mkdir -p "$made/.git/info" && printf %s {left_out} >>"$made/.git/info/exclude" || exit 71
exec 3<&0 </dev/null
{end}"#,
        start = made_beside(folder),
        left_out = quote(&workbench::left_out()),
        end = moved_there(),
    )
}

/// Start an empty project in `folder`.
pub fn begin(
    exec: &Exec,
    host: &Host,
    folder: &str,
    stop: &AtomicBool,
    progress: &mut dyn FnMut(Progress),
) -> Result<Placed, String> {
    progress(Progress {
        step: Step::Connect,
        percent: None,
    });
    let mut talk = Talk::start(exec.command(host, None, "sh", &["-c", &begin_script(folder)]))?;
    let input = talk.input.take().ok_or("could not write to ssh")?;
    let heard = talk.until_there(input, stop, None, progress);
    let code = talk.end();
    match heard {
        Heard::Said(said) => Ok(Placed::There(
            said.strip_prefix("there ").unwrap_or(folder).to_owned(),
        )),
        Heard::Stopped => Ok(Placed::Stopped),
        _ => Err(failed(host, folder, code, &talk.told())),
    }
}

// ---- This Mac sends its copy ---------------------------------------------------

/// Reads, on its input, where a shortened history begins, the names of the
/// commits, and the pack that holds them. This and not `git push`, which
/// cannot send more than one branch of a shortened history.
fn receive_script(folder: &str, origin: Option<&str>, branch: &str, main: Option<&str>) -> String {
    let mut known = String::new();
    if let Some(url) = origin {
        known.push_str(&format!("git remote add origin {} && ", quote(url)));
    }
    if let Some(main) = main {
        known.push_str(&format!(
            "git symbolic-ref refs/remotes/origin/HEAD {} && ",
            quote(&format!("refs/remotes/origin/{main}"))
        ));
    }
    format!(
        r#"{start}git init -q "$made" && cd "$made" || exit 71
while read -r word rest; do
  case "$word" in
    shallow) printf '%s\n' "$rest" >>.git/shallow ;;
    ref) printf 'create %s\n' "$rest" >>.git/arriving ;;
    pack) break ;;
  esac
done
git index-pack --stdin >/dev/null || exit 1
exec 3<&0 </dev/null
branch={branch}
# What Git LFS keeps elsewhere, this machine may not read either.
GIT_LFS_SKIP_SMUDGE=1; export GIT_LFS_SKIP_SMUDGE
{{ git update-ref --stdin <.git/arriving && rm .git/arriving && {known}git checkout -q "$branch"; }} >&2 || exit 1
if [ {has_origin} = yes ] && git show-ref -q --verify "refs/remotes/origin/$branch"; then
  git branch -q --set-upstream-to="origin/$branch" >&2
fi
{end}"#,
        start = made_beside(folder),
        branch = quote(branch),
        has_origin = if origin.is_some() { "yes" } else { "no" },
        end = moved_there(),
    )
}

/// Send the copy of the project in `from` on this Mac to `folder` on a host:
/// what it knows of its origin, its tags, and the branch that is checked out
/// with the commits that were not pushed yet. Uncommitted edits stay here.
pub fn copy(
    exec: &Exec,
    from: &str,
    host: &Host,
    folder: &str,
    stop: &AtomicBool,
    progress: &mut dyn FnMut(Progress),
) -> Result<Placed, String> {
    let ask = |args: &[&str]| {
        exec.git(&Host::Local, from, args)
            .ok()
            .map(|said| said.trim().to_owned())
            .filter(|said| !said.is_empty())
    };
    let main = ask(&["symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD"])
        .and_then(|name| name.strip_prefix("origin/").map(str::to_owned));
    let (branch, head) = ask(&["symbolic-ref", "-q", "--short", "HEAD"])
        .and_then(|branch| Some((branch, ask(&["rev-parse", "-q", "--verify", "HEAD"])?)))
        .ok_or("The copy on this Mac is not on a branch with a commit")?;
    let here = Location {
        host: Host::Local,
        path: from.to_owned(),
    };
    let origin = workbench::origin(exec, &here)
        .as_deref()
        .and_then(without_sign_in);
    let kept = ask(&[
        "for-each-ref",
        "--format=%(if)%(symref)%(then)%(else)%(refname) %(objectname)%(end)",
        "refs/remotes/origin",
        "refs/tags",
    ])
    .unwrap_or_default();
    let refs: Vec<String> = kept
        .lines()
        .filter(|line| !line.is_empty())
        .map(str::to_owned)
        .chain([format!("refs/heads/{branch} {head}")])
        .collect();
    // Where the history begins, when only the last part of it was cloned.
    let shallow = ask(&[
        "rev-parse",
        "--path-format=absolute",
        "--git-path",
        "shallow",
    ])
    .and_then(|file| std::fs::read_to_string(file).ok())
    .unwrap_or_default();

    progress(Progress {
        step: Step::Connect,
        percent: None,
    });
    let script = receive_script(folder, origin.as_deref(), &branch, main.as_deref());
    let mut there = Talk::start(exec.command(host, None, "sh", &["-c", &script]))?;
    let mut to = there.input.take().ok_or("could not write to ssh")?;
    let words = shallow
        .lines()
        .map(|commit| format!("shallow {commit}\n"))
        .chain(refs.iter().map(|line| format!("ref {line}\n")))
        .chain(["pack\n".to_owned()])
        .collect::<String>();
    // When it does not listen any more, it says below why that is.
    let _ = to.write_all(words.as_bytes()).and_then(|()| to.flush());

    let mut pack = exec.command(
        &Host::Local,
        Some(from),
        "git",
        &[
            "pack-objects",
            "--revs",
            "--stdout",
            "--delta-base-offset",
            "--progress",
            "--all-progress",
        ],
    );
    pack.env("LC_ALL", "C");
    // Its output is the script's input, which stays open here for the word
    // that the project may be moved.
    let last = to.as_fd().try_clone_to_owned().map_err(|e| e.to_string())?;
    let mut packing = Talk::into(pack, Stdio::from(to))?;
    if let Some(mut input) = packing.input.take() {
        let commits: String = refs
            .iter()
            .filter_map(|line| line.split_once(' '))
            .map(|(_, commit)| format!("{commit}\n"))
            .collect();
        let _ = input.write_all(commits.as_bytes());
    }
    if packing.listen(stop, None, progress) == Heard::Stopped {
        packing.kill();
        drop(last);
        there.end();
        return Ok(Placed::Stopped);
    }
    let packed = packing.end();
    progress(Progress {
        step: Step::Unpack,
        percent: None,
    });
    // Without the whole pack, the script is to see its input end.
    let last = std::fs::File::from(last);
    let heard = if packed == Some(0) {
        there.until_there(last, stop, None, &mut |_| ())
    } else {
        drop(last);
        there.listen(stop, None, &mut |_| ())
    };
    let code = there.end();
    match heard {
        Heard::Said(said) => Ok(Placed::There(
            said.strip_prefix("there ").unwrap_or(folder).to_owned(),
        )),
        Heard::Stopped => Ok(Placed::Stopped),
        // Killed by a closed pipe it has no code: then the host says why.
        _ if packed.is_some_and(|code| code != 0) && code == Some(1) => Err(format!(
            "The copy on this Mac could not be read: {}",
            reason(&packing.told())
        )),
        _ => Err(failed(host, folder, code, &there.told())),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;
    use std::path::{Path, PathBuf};

    fn temp(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("cn-placing-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        // As git and `pwd -P` name it: macOS keeps its temporary folder
        // behind a link.
        std::fs::canonicalize(dir).unwrap()
    }

    fn sh(cwd: &Path, script: &str) -> String {
        let done = Command::new("sh")
            .args(["-ec", script])
            .current_dir(cwd)
            .env("GIT_CONFIG_NOSYSTEM", "1")
            .output()
            .unwrap();
        assert!(
            done.status.success(),
            "{script}: {}",
            String::from_utf8_lossy(&done.stderr)
        );
        String::from_utf8_lossy(&done.stdout).trim().to_owned()
    }

    /// A project with an origin, two branches there and one more commit here.
    fn project(dir: &Path) -> PathBuf {
        sh(
            dir,
            r#"git init -q --bare origin.git; git -C origin.git symbolic-ref HEAD refs/heads/main
git init -q shop; cd shop; git symbolic-ref HEAD refs/heads/main
git config user.name t; git config user.email t@example.invalid; git config commit.gpgsign false
echo one > "a file.txt"; git add .; git commit -qm one; git tag v1
git remote add origin ../origin.git; git push -q origin main
git checkout -q -b topic; echo two >> "a file.txt"; git commit -qam two; git push -q origin topic
git fetch -q; git symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
git branch -q codenib/task-01 main
echo three >> "a file.txt"; git commit -qam three; echo four >> "a file.txt""#,
        );
        dir.join("shop")
    }

    /// The home folder of the host that [`exec`]'s `ssh` reaches.
    fn home(dir: &Path) -> PathBuf {
        dir.join("home")
    }

    /// An `ssh` that is this machine, with another home, for tests without a
    /// server.
    fn exec(dir: &Path) -> Exec {
        let bin = dir.join("bin");
        std::fs::create_dir_all(&bin).unwrap();
        std::fs::create_dir_all(home(dir)).unwrap();
        std::fs::write(
            bin.join("ssh"),
            format!(
                "#!/bin/sh\nwhile :; do case \"$1\" in -o|-F|-p) shift 2;; --) shift;; -*) shift;; *) break;; esac; done\nshift\nHOME={}; export HOME\nexec sh -c \"$*\"\n",
                quote(home(dir).to_str().unwrap())
            ),
        )
        .unwrap();
        std::fs::set_permissions(bin.join("ssh"), std::fs::Permissions::from_mode(0o755)).unwrap();
        let path = std::env::var("PATH").unwrap_or_default();
        Exec::new(format!("{}:{path}", bin.display()), dir.join("control"))
    }

    fn running() -> AtomicBool {
        AtomicBool::new(false)
    }

    fn leftovers(dir: &Path) -> Vec<String> {
        std::fs::read_dir(dir)
            .unwrap()
            .flatten()
            .map(|e| e.file_name().to_string_lossy().into_owned())
            .filter(|name| name.starts_with(".codenib-"))
            .collect()
    }

    #[test]
    fn a_folder_is_typed_in_the_home_or_from_the_top() {
        assert_eq!(folder_word("~/a b/c/").unwrap(), "\"$HOME\"/'a b/c'");
        assert_eq!(folder_word(" /srv/it's ").unwrap(), r"'/srv/it'\''s'");
        for wrong in [
            "", "~", "/", "~/", "shop", "~me/x", "~/../x", "/a//b", "/a/./b", "/a\nb",
        ] {
            assert!(folder_word(wrong).is_err(), "{wrong:?}");
        }
    }

    #[test]
    fn reads_how_far_git_is() {
        let at = |line| progress_of(line).map(|p| (p.step, p.percent));
        assert_eq!(
            at("Receiving objects:  62% (62/100), 1.2 MiB | 3 MiB/s"),
            Some((Step::Receive, Some(62)))
        );
        assert_eq!(
            at("Writing objects: 100% (5/5), done."),
            Some((Step::Receive, Some(100)))
        );
        assert_eq!(
            at("remote: Compressing objects:   3% (1/30)"),
            Some((Step::Connect, None))
        );
        assert_eq!(at("Updating files:  8% (1/12)"), Some((Step::Unpack, None)));
        assert_eq!(at("Cloning into 'x'..."), None);
        assert_eq!(at("fatal: something"), None);
    }

    #[test]
    fn tells_no_access_from_no_network() {
        for told in [
            "fatal: could not read Username for 'https://github.com': terminal prompts disabled",
            "remote: Repository not found.\nfatal: repository 'https://github.com/a/b.git/' not found",
            "git@github.com: Permission denied (publickey).\nfatal: Could not read from remote repository.",
            "Host key verification failed.\nfatal: Could not read from remote repository.",
            "fatal: unable to access 'https://github.com/a/b.git/': The requested URL returned error: 403",
        ] {
            assert_eq!(refusal(told), Some(Placed::NoAccess), "{told}");
        }
        for told in [
            "fatal: unable to access 'https://github.com/a/b.git/': Could not resolve host: github.com",
            "ssh: connect to host github.com port 22: Connection timed out\nfatal: Could not read from remote repository.",
            "fatal: unable to access 'https://github.com/a/b.git/': SSL certificate problem",
        ] {
            assert_eq!(refusal(told), Some(Placed::NoNetwork), "{told}");
        }
        assert_eq!(refusal("fatal: write error: No space left on device"), None);
        assert_eq!(
            refusal("mkdir: cannot create directory: Permission denied"),
            None
        );
    }

    #[test]
    fn an_address_goes_without_its_sign_in() {
        for (url, clean) in [
            (
                "https://me:secret@git.example.com/a/b.git",
                "https://git.example.com/a/b.git",
            ),
            (
                "https://token@git.example.com:8443/a/b",
                "https://git.example.com:8443/a/b",
            ),
            (
                "ssh://git:secret@git.example.com:22/a/b",
                "ssh://git@git.example.com:22/a/b",
            ),
            ("git@git.example.com:a/b.git", "git@git.example.com:a/b.git"),
        ] {
            assert_eq!(without_sign_in(url).as_deref(), Some(clean));
        }
        assert_eq!(without_sign_in("/srv/git/a.git"), None);
        assert_eq!(without_sign_in("file:///srv/git/a.git"), None);
        assert_eq!(
            sources("github.com/a/b", Some("https://x:y@github.com/A/B")),
            ["https://github.com/a/b.git", "git@github.com:a/b.git"]
        );
        assert_eq!(
            sources(
                "git.example.com/a/b",
                Some("https://x:y@git.example.com/a/b")
            ),
            ["https://git.example.com/a/b"]
        );
        assert!(sources("root:abc", None).is_empty());
    }

    #[test]
    fn looks_before_it_makes_anything() {
        let dir = temp("look");
        let shop = project(&dir);
        let exec = exec(&dir);
        let id = workbench::identity(
            &exec,
            &Location {
                host: Host::Local,
                path: shop.display().to_string(),
            },
        );
        let host = Host::Ssh("box".into());
        let at = |path: &str| look(&exec, &host, &format!("{}/{path}", dir.display()), &id);
        let real = |path: &str| dir.join(path).display().to_string();

        assert_eq!(at("new/one"), Ok(Spot::Free(real("new/one"))));
        std::fs::create_dir_all(dir.join("empty")).unwrap();
        assert_eq!(at("empty"), Ok(Spot::Free(real("empty"))));
        assert_eq!(at("shop"), Ok(Spot::Taken(real("shop"))));
        // A folder of the project is the project; a link leads to it.
        sh(&shop, "mkdir -p docs; echo x > docs/x.md");
        assert_eq!(at("shop/docs"), Ok(Spot::Taken(real("shop"))));
        sh(&dir, "ln -s shop link");
        assert_eq!(at("link"), Ok(Spot::Taken(real("shop"))));

        sh(
            &dir,
            "mkdir other full; echo x > full/x; git init -q other; git -C other remote add origin https://github.com/a/b; git -C shop worktree add -q ../tree topic~1",
        );
        let refused = |path: &str| at(path).unwrap_err();
        assert!(refused("other").contains("holds another project, github.com/a/b"));
        assert!(refused("full").contains("has other files in it"));
        assert!(refused("full/x").contains("not a folder"));
        assert!(refused("tree").contains("is a worktree"));
        assert!(!dir.join("new").exists());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_machine_clones_it_whole_or_not_at_all() {
        let dir = temp("clone");
        project(&dir);
        let exec = exec(&dir);
        let host = Host::Ssh("box".into());
        let origin = format!("file://{}/origin.git", dir.display());
        let folder = dir.join("far away/it's shop");
        let folder = folder.to_str().unwrap();
        let mut seen = Vec::new();
        let mut progress = |p: Progress| seen.push(p);

        // The first address cannot be read, the second can.
        let urls = [format!("file://{}/no.git", dir.display()), origin.clone()];
        let refused = clone(
            &exec,
            &host,
            &urls[..1],
            folder,
            &[],
            &running(),
            &mut progress,
        );
        // Git says of a file that it "does not appear to be a git repository",
        // and then what it says of any origin it cannot read.
        assert_eq!(refused, Ok(Placed::NoAccess));
        assert!(!Path::new(folder).exists());
        let there = clone(&exec, &host, &urls, folder, &[], &running(), &mut progress);
        assert_eq!(there, Ok(Placed::There(folder.to_owned())));
        assert_eq!(
            sh(Path::new(folder), "cat 'a file.txt'; git branch"),
            "one\n* main"
        );
        assert!(seen.iter().any(|p| p.step == Step::Receive));

        // Its folder may be there, but empty; what is in one stays.
        let empty = dir.join("empty");
        std::fs::create_dir_all(&empty).unwrap();
        let to = |path: &Path| {
            clone(
                &exec,
                &host,
                &urls[1..],
                path.to_str().unwrap(),
                &[],
                &running(),
                &mut |_| (),
            )
        };
        assert_eq!(to(&empty), Ok(Placed::There(empty.display().to_string())));
        let refused = to(&empty).unwrap_err();
        assert!(refused.contains("has files in it by now"), "{refused}");
        // No folder can be made in a file.
        let refused = to(&empty.join("a file.txt/x")).unwrap_err();
        assert!(refused.contains("cannot be made on box"), "{refused}");
        assert!(leftovers(&dir).is_empty());
        assert!(leftovers(&dir.join("far away")).is_empty());
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// A `git` that takes its time and then says what it did, on this Mac and
    /// on the host. The host's is in its home: a login shell may put the
    /// system's folders before all of PATH, as macOS's does.
    fn slow_git(dir: &Path) {
        for bin in [dir.join("bin"), home(dir).join(".local/bin")] {
            std::fs::create_dir_all(&bin).unwrap();
            let git = bin.join("git");
            std::fs::write(
                &git,
                "#!/bin/sh\nfor to; do :; done\nmkdir -p \"$to\"; echo x > \"$to/x\"\necho 'Receiving objects:  10% (1/10)' >&2\nexec sleep 30\n",
            )
            .unwrap();
            std::fs::set_permissions(&git, std::fs::Permissions::from_mode(0o755)).unwrap();
        }
    }

    #[test]
    fn one_that_is_stopped_leaves_nothing_there() {
        let dir = temp("stop");
        let exec = exec(&dir);
        slow_git(&dir);
        for host in [Host::Ssh("box".into()), Host::Local] {
            let stop = running();
            let since = Instant::now();
            let ended = clone(
                &exec,
                &host,
                &["https://example.invalid/x".to_owned()],
                dir.join("made/shop").to_str().unwrap(),
                &[],
                &stop,
                &mut |p| {
                    if p.step == Step::Receive {
                        assert_eq!(leftovers(&dir.join("made")).len(), 1);
                        stop.store(true, Ordering::Relaxed);
                    }
                },
            );
            assert_eq!(ended, Ok(Placed::Stopped));
            assert!(since.elapsed() < Duration::from_secs(10));
            assert_eq!(std::fs::read_dir(dir.join("made")).unwrap().count(), 0);
        }
        let _ = std::fs::remove_dir_all(&dir);
    }

    fn check_copy(exec: &Exec, host: &Host, dir: &Path) {
        let shop = project(dir);
        let from = shop.to_str().unwrap();
        let folder = dir.join("far away/shop copy");
        let to = folder.to_str().unwrap();
        let mut seen = Vec::new();
        let there = copy(exec, from, host, to, &running(), &mut |p| seen.push(p));
        assert_eq!(there, Ok(Placed::There(to.to_owned())));
        assert!(seen.iter().any(|p| p.step == Step::Receive), "{seen:?}");
        // The branch that is checked out, with the commit that was not pushed
        // and without the edit that was not committed.
        assert_eq!(
            sh(&folder, "cat 'a file.txt'; git status --short"),
            "one\ntwo\nthree"
        );
        assert_eq!(
            sh(&folder, "git for-each-ref --format='%(refname) %(symref)' | sed 's/ $//'"),
            "refs/heads/topic\nrefs/remotes/origin/HEAD refs/remotes/origin/main\nrefs/remotes/origin/main\nrefs/remotes/origin/topic\nrefs/tags/v1"
        );
        assert_eq!(
            sh(
                &folder,
                "git fsck 2>&1; ls .git/arriving 2>&1 | grep -v 'No such' || :"
            ),
            ""
        );
        assert!(leftovers(&dir.join("far away")).is_empty());
        // Its origin goes along without a sign-in, so it is the same project.
        sh(
            &shop,
            "git remote set-url origin https://me:secret@git.example.com/a/b.git",
        );
        let second = dir.join("second");
        let there = copy(
            exec,
            from,
            host,
            second.to_str().unwrap(),
            &running(),
            &mut |_| (),
        );
        assert!(matches!(there, Ok(Placed::There(_))), "{there:?}");
        assert_eq!(
            sh(
                &second,
                "git config --get remote.origin.url; git rev-parse --abbrev-ref '@{u}'"
            ),
            "https://git.example.com/a/b.git\norigin/topic"
        );
        // Files in the way: nothing is changed and nothing stays behind.
        let refused = copy(exec, from, host, from, &running(), &mut |_| ()).unwrap_err();
        assert!(refused.contains("has files in it by now"), "{refused}");
        assert!(leftovers(dir).is_empty());
    }

    #[test]
    fn this_macs_copy_goes_to_a_machine() {
        let dir = temp("copy");
        check_copy(&exec(&dir), &Host::Ssh("box".into()), &dir);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_shortened_history_goes_as_it_is() {
        let dir = temp("shallow");
        project(&dir);
        sh(
            &dir,
            "git clone -q --depth 1 --no-single-branch file://$PWD/origin.git short",
        );
        let to = dir.join("made/short");
        let there = copy(
            &exec(&dir),
            dir.join("short").to_str().unwrap(),
            &Host::Ssh("box".into()),
            to.to_str().unwrap(),
            &running(),
            &mut |_| (),
        );
        assert_eq!(there, Ok(Placed::There(to.display().to_string())));
        assert_eq!(
            sh(&to, "git log --format=%s origin/topic; git log --format=%s; git rev-parse --is-shallow-repository; git fsck 2>&1"),
            "two\none\ntrue"
        );
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_copy_that_cannot_be_sent_leaves_nothing_there() {
        let dir = temp("copy-stop");
        let shop = project(&dir);
        let exec = exec(&dir);
        let host = Host::Ssh("box".into());
        let to = dir.join("made/shop");
        let stop = running();
        let ended = copy(
            &exec,
            shop.to_str().unwrap(),
            &host,
            to.to_str().unwrap(),
            &stop,
            &mut |_| stop.store(true, Ordering::Relaxed),
        );
        assert_eq!(ended, Ok(Placed::Stopped));
        sh(&dir, "git init -q bare-of-commits");
        let none = dir.join("bare-of-commits");
        let refused = copy(
            &exec,
            none.to_str().unwrap(),
            &host,
            to.to_str().unwrap(),
            &running(),
            &mut |_| (),
        );
        assert!(refused
            .unwrap_err()
            .contains("not on a branch with a commit"));
        assert!(!to.exists());
        assert!(!dir.join("made").exists() || leftovers(&dir.join("made")).is_empty());
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// An empty project that git keeps, in a folder nothing was in.
    fn check_new(exec: &Exec, host: &Host, dir: &Path) {
        let folder = dir.join("new projects/it's notes");
        let typed = folder.display().to_string();
        let Spot::Free(free) = look(exec, host, &typed, "").unwrap() else {
            panic!("nothing is there yet");
        };
        let made = begin(exec, host, &free, &running(), &mut |_| ()).unwrap();
        assert_eq!(made, Placed::There(typed.clone()));
        assert_eq!(leftovers(folder.parent().unwrap()), Vec::<String>::new());
        assert_eq!(sh(&folder, "ls -A"), ".git");
        assert_eq!(sh(&folder, "git status --porcelain"), "");
        assert!(sh(&folder, "git rev-parse -q --verify HEAD || echo none") == "none");
        // Keys are left out from the start.
        sh(&folder, "echo KEY=1 > .env; echo hi > a.txt");
        assert_eq!(sh(&folder, "git status --porcelain"), "?? a.txt");
        // A second one is not made where the first is.
        let error = look(exec, host, &typed, "").unwrap_err();
        assert!(error.contains("holds another project"), "{error}");
        std::fs::write(dir.join("a file"), "x").unwrap();
        let inside_a_file = dir.join("a file/new").display().to_string();
        let error = begin(exec, host, &inside_a_file, &running(), &mut |_| ()).unwrap_err();
        assert!(error.contains("cannot be made on"), "{error}");
    }

    #[test]
    fn a_new_project_starts_empty() {
        let dir = temp("new");
        let exec = exec(&dir);
        check_new(&exec, &Host::Local, &dir.join("mac"));
        check_new(&exec, &Host::Ssh("box".to_owned()), &dir.join("box"));
        // Stopped before it is there, it is not there.
        let folder = dir.join("stopped").display().to_string();
        let made = begin(
            &exec,
            &Host::Local,
            &folder,
            &AtomicBool::new(true),
            &mut |_| (),
        );
        assert_eq!(made.unwrap(), Placed::Stopped);
        assert!(!Path::new(&folder).exists());
        assert_eq!(leftovers(&dir), Vec::<String>::new());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn a_new_projects_branch_is_named_as_the_person_names_one() {
        let dir = temp("branch");
        let exec = exec(&dir);
        let branch = |name: &str, config: &str| {
            let home = dir.join(name);
            std::fs::create_dir_all(&home).unwrap();
            std::fs::write(home.join(".gitconfig"), config).unwrap();
            let folder = home.join("p");
            let mut command = exec.command(
                &Host::Local,
                None,
                "sh",
                &["-c", &begin_script(&folder.display().to_string())],
            );
            command
                .env("HOME", &home)
                .env_remove("XDG_CONFIG_HOME")
                .env("GIT_CONFIG_NOSYSTEM", "1");
            let mut talk = Talk::start(command).unwrap();
            let input = talk.input.take().unwrap();
            talk.until_there(input, &running(), None, &mut |_| ());
            talk.end();
            sh(&folder, "git symbolic-ref --short HEAD")
        };
        assert_eq!(branch("plain", ""), "main");
        assert_eq!(branch("own", "[init]\n\tdefaultBranch = trunk\n"), "trunk");
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn one_stopped_as_it_is_done_does_not_turn_up() {
        let dir = temp("late-stop");
        let shop = project(&dir);
        let exec = exec(&dir);
        let host = Host::Ssh("box".into());
        let origin = format!("file://{}/origin.git", dir.display());
        for copied in [false, true] {
            let to = dir.join("made/shop");
            let folder = to.to_str().unwrap();
            let stop = running();
            // The host has all of it, and time to finish, before this end
            // sees that the person stopped it.
            let mut late = |seen: Progress| {
                if seen.percent == Some(100) {
                    stop.store(true, Ordering::Relaxed);
                    thread::sleep(Duration::from_millis(700));
                }
            };
            let ended = if copied {
                let from = shop.to_str().unwrap();
                copy(&exec, from, &host, folder, &stop, &mut late)
            } else {
                clone(
                    &exec,
                    &host,
                    &[origin.clone()],
                    folder,
                    &[],
                    &stop,
                    &mut late,
                )
            };
            assert_eq!(ended, Ok(Placed::Stopped), "copied: {copied}");
            assert!(!to.exists(), "copied: {copied}");
            assert!(leftovers(&dir.join("made")).is_empty(), "copied: {copied}");
        }
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// Over a real SSH server, when one is given (see `workbench`'s test).
    #[test]
    fn puts_a_project_on_a_test_host() {
        let (Ok(config), Ok(alias)) = (
            std::env::var("CODENIB_TEST_SSH_CONFIG"),
            std::env::var("CODENIB_TEST_SSH_HOST"),
        ) else {
            return;
        };
        let mut exec = Exec::new(
            std::env::var("PATH").unwrap(),
            PathBuf::from(format!("/tmp/cnplc-{}", std::process::id())),
        );
        exec.ssh_options = vec!["-F".into(), config];
        let host = Host::Ssh(alias);
        let dir = temp("ssh");
        check_copy(&exec, &host, &dir);

        let origin = format!("file://{}/origin.git", dir.display());
        let folder = dir.join("cloned/shop");
        let to = folder.to_str().unwrap();
        let run = |stop: &AtomicBool, progress: &mut dyn FnMut(Progress)| {
            clone(&exec, &host, &[origin.clone()], to, &[], stop, progress)
        };
        // Stopped as it connects, it is gone from the host as well.
        let stop = running();
        let ended = run(&stop, &mut |_| stop.store(true, Ordering::Relaxed));
        assert_eq!(ended, Ok(Placed::Stopped));
        // The host clears up by itself, after this end has gone.
        let limit = Instant::now() + Duration::from_secs(5);
        let cloned = dir.join("cloned");
        while cloned.exists() && !leftovers(&cloned).is_empty() {
            assert!(Instant::now() < limit, "{:?}", leftovers(&cloned));
            thread::sleep(Duration::from_millis(50));
        }
        assert_eq!(
            run(&running(), &mut |_| ()),
            Ok(Placed::There(to.to_owned()))
        );
        let _ = std::fs::remove_dir_all(&dir);
    }
}
