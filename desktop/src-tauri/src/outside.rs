//! What reaches the app from outside its window: `codenib app` and the agents
//! that use it (`codenib/control/`), by files in `~/.codenib/running/` that only
//! this user can write. A request there opens a project, as ⌘O does; threads
//! are driven through each project's own service. Also the app's own small
//! repository, where the person tells CodeNib itself what to do.

use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::Duration;

use serde::Deserialize;
use tauri::{AppHandle, Emitter};

use crate::{add_repository, clone_repository, search_path, Added, RepoView};

/// How often requests are looked for: one stat of a folder.
const EVERY: Duration = Duration::from_millis(700);

/// Where CodeNib keeps its own state (`codenib/paths.py`).
fn state_dir() -> Option<PathBuf> {
    match std::env::var_os("CODENIB_HOME").filter(|v| !v.is_empty()) {
        Some(folder) => Some(PathBuf::from(folder)),
        None => std::env::var_os("HOME").map(|home| PathBuf::from(home).join(".codenib")),
    }
}

fn home_folder() -> Option<PathBuf> {
    state_dir().map(|folder| folder.join("home"))
}

pub fn is_home(key: &str) -> bool {
    home_folder().is_some_and(|folder| Path::new(key) == folder)
}

fn git(folder: &Path, arguments: &[&str]) -> Result<(), String> {
    let done = Command::new("git")
        .arg("-C")
        .arg(folder)
        .args([
            "-c",
            "user.name=CodeNib",
            "-c",
            "user.email=codenib@localhost",
        ])
        .args([
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
        ])
        .args(arguments)
        .env("PATH", search_path())
        .output()
        .map_err(|error| format!("could not run git: {error}"))?;
    if done.status.success() {
        return Ok(());
    }
    Err(String::from_utf8_lossy(&done.stderr).trim().to_owned())
}

/// Make the app's own repository, once.
fn make_home(folder: &Path) -> Result<(), String> {
    if folder.join(".git").is_dir() && git(folder, &["rev-parse", "-q", "--verify", "HEAD"]).is_ok()
    {
        return Ok(());
    }
    std::fs::create_dir_all(folder).map_err(|error| error.to_string())?;
    std::fs::write(
        folder.join("README.md"),
        "# CodeNib\n\nThe app keeps its own conversations here. It holds no code.\n",
    )
    .map_err(|error| error.to_string())?;
    std::fs::write(folder.join(".gitignore"), ".codenib/\n").map_err(|error| error.to_string())?;
    git(folder, &["init", "-q"])?;
    git(folder, &["add", "README.md", ".gitignore"])?;
    git(folder, &["commit", "-q", "-m", "Start"])
}

/// The project in which the person talks to CodeNib itself.
#[tauri::command]
pub async fn open_home(app: AppHandle) -> Result<RepoView, String> {
    let folder = home_folder().ok_or("no home folder")?;
    let at = folder.clone();
    tauri::async_runtime::spawn_blocking(move || make_home(&at))
        .await
        .map_err(|error| error.to_string())??;
    let added = add_repository(app, folder.display().to_string(), None).await?;
    Ok(added.project)
}

#[derive(Deserialize)]
struct Asked {
    open: String,
}

/// Requests that wait, oldest first; each is taken away as it is read.
fn take(folder: &Path) -> Vec<(PathBuf, String)> {
    let Ok(entries) = std::fs::read_dir(folder) else {
        return Vec::new();
    };
    let mut files: Vec<PathBuf> = entries
        .flatten()
        .map(|entry| entry.path())
        .filter(|path| {
            let name = path.file_name().unwrap_or_default().to_string_lossy();
            !name.starts_with('.') && name.ends_with(".json") && !name.ends_with(".said.json")
        })
        .collect();
    files.sort();
    files
        .into_iter()
        .filter_map(|path| {
            let text = std::fs::read_to_string(&path).ok();
            let _ = std::fs::remove_file(&path);
            let asked: Asked = serde_json::from_str(&text?).ok()?;
            Some((path.with_extension("said.json"), asked.open))
        })
        .collect()
}

async fn open(app: &AppHandle, asked: String) -> Result<Added, String> {
    let path = if Path::new(&asked).is_absolute() {
        asked
    } else {
        clone_repository(app.clone(), asked).await?
    };
    add_repository(app.clone(), path, None).await
}

fn write_private(path: &Path, text: &str) -> std::io::Result<()> {
    use std::io::Write;
    let mut options = std::fs::OpenOptions::new();
    options.write(true).create(true).truncate(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    // Whole or not there: the one that waits for it reads it at once.
    let draft = path.with_extension("draft");
    options.open(&draft)?.write_all(text.as_bytes())?;
    std::fs::rename(draft, path)
}

/// Say that this app takes requests, and take them for as long as it runs.
pub fn listen(app: AppHandle) {
    let Some(running) = state_dir().map(|folder| folder.join("running")) else {
        return;
    };
    if std::fs::create_dir_all(&running).is_err() {
        return;
    }
    let me = serde_json::json!({ "pid": std::process::id() }).to_string();
    if let Err(error) = write_private(&running.join("app.json"), &me) {
        eprintln!("CodeNib: other programs cannot open projects here: {error}");
        return;
    }
    let asks = running.join("open");
    // One left by a program that gave up long ago opens nothing now.
    let _ = take(&asks);
    std::thread::spawn(move || loop {
        std::thread::sleep(EVERY);
        for (answer, asked) in take(&asks) {
            let app = app.clone();
            tauri::async_runtime::spawn(async move {
                let said = match open(&app, asked).await {
                    Ok(added) => {
                        let _ = app.emit("codenib://projects", &added.project.path);
                        serde_json::json!({ "path": added.project.path })
                    }
                    Err(error) => serde_json::json!({ "error": error }),
                };
                if let Err(error) = write_private(&answer, &said.to_string()) {
                    eprintln!("CodeNib: could not answer {}: {error}", answer.display());
                }
            });
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scratch(name: &str) -> PathBuf {
        let folder = std::env::temp_dir().join(format!("codenib-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&folder);
        std::fs::create_dir_all(&folder).unwrap();
        folder
    }

    #[test]
    fn a_request_is_taken_once_and_answered_beside_it() {
        let folder = scratch("asks");
        std::fs::write(folder.join("a.json"), r#"{"open": "/x"}"#).unwrap();
        std::fs::write(folder.join("a.said.json"), "{}").unwrap();
        std::fs::write(folder.join(".b.json.12"), "{").unwrap();
        std::fs::write(folder.join("c.json"), "not json").unwrap();
        assert_eq!(
            take(&folder),
            [(folder.join("a.said.json"), "/x".to_owned())]
        );
        assert!(take(&folder).is_empty());
        std::fs::remove_dir_all(folder).unwrap();
    }

    #[test]
    fn the_apps_own_repository_is_made_once() {
        let folder = scratch("home").join("home");
        make_home(&folder).unwrap();
        let first = std::fs::read(folder.join(".git/HEAD")).unwrap();
        make_home(&folder).unwrap();
        assert_eq!(first, std::fs::read(folder.join(".git/HEAD")).unwrap());
        git(&folder, &["rev-parse", "-q", "--verify", "HEAD~1"]).unwrap_err();
        std::fs::remove_dir_all(folder.parent().unwrap()).unwrap();
    }
}
