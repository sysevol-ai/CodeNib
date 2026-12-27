// SPDX-FileCopyrightText: 2026 CodeNib Contributors
//
// SPDX-License-Identifier: Apache-2.0

//! Keeps the app up to date from its GitHub releases.
//!
//! A new version replaces the app only if it is signed by the developer who
//! signed the running one, notarized by Apple, and as new as the release says:
//! whoever could change a release's files still could not get another program
//! installed. A copy signed by no developer has no signature to compare with,
//! so there the release page is opened instead. Such copies hear of
//! pre-releases too: a release that is not notarized is always marked as one.
//! So does a beta (`1.0.0-beta.2`), until the version it led to is out.

use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::Duration;

use serde::Serialize;
use serde_json::Value;

const RELEASES: &str = "https://api.github.com/repos/sysevol-ai/CodeNib/releases?per_page=50";
/// Where a release's files are; nothing is downloaded from elsewhere.
const FILES: &str = "https://github.com/sysevol-ai/CodeNib/releases/download/";
/// A disk image is some 150 MB; more than this is not one.
const MAX_IMAGE: u64 = 1 << 30;

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Found {
    pub version: String,
    /// The release's page, to read what is new.
    pub page: String,
    #[serde(skip)]
    image: String,
    #[serde(skip)]
    sums: String,
}

/// A version, in the order versions come: `1.0.0-beta.2` is after
/// `1.0.0-beta.1` and before `1.0.0`, whose last number is the highest.
fn numbers(version: &str) -> Option<[u64; 4]> {
    let (version, beta) = match version.split_once('-') {
        Some((version, name)) => (version, name.strip_prefix("beta.")?.parse().ok()?),
        None => (version, u64::MAX),
    };
    let mut parts = version.split('.').map(|part| part.parse().ok());
    let found = [parts.next()??, parts.next()??, parts.next()??, beta];
    parts.next().is_none().then_some(found)
}

/// The newest release of the app that is newer than `current`; a pre-release
/// only if `early` or if `current` is a beta itself. The Python package's releases are in the same list.
pub fn newest(releases: &Value, current: &str, early: bool) -> Option<Found> {
    let current = numbers(current)?;
    let early = early || current[3] != u64::MAX;
    releases
        .as_array()?
        .iter()
        .filter(|release| release["draft"] == false)
        .filter(|release| early || release["prerelease"] == false)
        .filter_map(|release| {
            let version = release["tag_name"].as_str()?.strip_prefix("desktop-v")?;
            let number = numbers(version)?;
            let file = |wanted: &dyn Fn(&str) -> bool| {
                release["assets"].as_array()?.iter().find_map(|asset| {
                    let url = asset["browser_download_url"].as_str()?;
                    (url.starts_with(FILES) && wanted(url)).then(|| url.to_owned())
                })
            };
            let found = Found {
                version: version.to_owned(),
                page: release["html_url"].as_str()?.to_owned(),
                image: file(&|url| url.ends_with(".dmg"))?,
                sums: file(&|url| url.ends_with("/SHA256SUMS"))?,
            };
            (number > current).then_some((number, found))
        })
        .max_by_key(|(number, _)| *number)
        .map(|(_, found)| found)
}

fn agent(seconds: u64) -> ureq::Agent {
    ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(20))
        .timeout_read(Duration::from_secs(seconds))
        .user_agent("CodeNib-desktop")
        .build()
}

pub fn check(current: &str, early: bool) -> Result<Option<Found>, String> {
    let releases: Value = agent(20)
        .get(RELEASES)
        .set("Accept", "application/vnd.github+json")
        .call()
        .map_err(|error| format!("could not ask GitHub for new versions: {error}"))?
        .into_json()
        .map_err(|error| error.to_string())?;
    Ok(newest(&releases, current, early))
}

/// The app this program runs from: `…/CodeNib.app`.
pub fn running_app() -> Option<PathBuf> {
    let program = std::env::current_exe().ok()?;
    let app = program.parent()?.parent()?.parent()?;
    (app.extension()? == "app").then(|| app.to_owned())
}

fn said(program: &str, arguments: &[&str]) -> Result<String, String> {
    let done = Command::new(program)
        .args(arguments)
        .stdin(Stdio::null())
        .output()
        .map_err(|error| format!("{program}: {error}"))?;
    let words = format!(
        "{}{}",
        String::from_utf8_lossy(&done.stdout),
        String::from_utf8_lossy(&done.stderr)
    );
    if done.status.success() {
        Ok(words)
    } else {
        Err(words.trim().to_owned())
    }
}

/// The developer in what `codesign --display` says; a build signed by no one
/// has none.
fn team_in(words: &str) -> Option<String> {
    let team = words
        .lines()
        .find_map(|line| line.strip_prefix("TeamIdentifier="))?
        .trim();
    let sound = !team.is_empty() && team.chars().all(|c| c.is_ascii_alphanumeric());
    sound.then(|| team.to_owned())
}

pub fn team_of(app: &Path) -> Option<String> {
    let path = app.to_str()?;
    team_in(&said("/usr/bin/codesign", &["--display", "--verbose=2", path]).ok()?)
}

/// The checksum listed for `name`.
fn listed(sums: &str, name: &str) -> Option<String> {
    sums.lines().find_map(|line| {
        let (sum, file) = line.split_once(char::is_whitespace)?;
        let same = file.trim_start().trim_start_matches('*') == name;
        (same && sum.len() == 64).then(|| sum.to_ascii_lowercase())
    })
}

/// Where the new app waits, beside the one it takes the place of.
fn waiting(app: &Path) -> PathBuf {
    app.with_file_name(".CodeNib.app.new")
}

/// Undoes what `prepare` had open, however it ends.
struct Work {
    folder: PathBuf,
    kept: bool,
    new: PathBuf,
}

impl Drop for Work {
    fn drop(&mut self) {
        let image = self.folder.join("image");
        let _ = said(
            "/usr/bin/hdiutil",
            &["detach", "-quiet", &image.to_string_lossy()],
        );
        let _ = std::fs::remove_dir_all(&self.folder);
        if !self.kept {
            let _ = std::fs::remove_dir_all(&self.new);
        }
    }
}

/// Download the new version, check it, and leave it beside the app.
pub fn prepare(found: &Found, app: &Path, team: &str) -> Result<(), String> {
    let folder = std::env::temp_dir().join(format!("codenib-update-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&folder);
    let mut work = Work {
        folder: folder.clone(),
        kept: false,
        new: waiting(app),
    };
    std::fs::create_dir_all(folder.join("image")).map_err(|error| error.to_string())?;
    let name = found.image.rsplit('/').next().unwrap_or("CodeNib.dmg");
    let image = folder.join("CodeNib.dmg");
    let failed = |error: ureq::Error| format!("could not download the new version: {error}");
    let sums = agent(30)
        .get(&found.sums)
        .call()
        .map_err(failed)?
        .into_string()
        .map_err(|error| error.to_string())?;
    let answer = agent(60).get(&found.image).call().map_err(failed)?;
    let mut file = std::fs::File::create(&image).map_err(|error| error.to_string())?;
    std::io::copy(&mut answer.into_reader().take(MAX_IMAGE), &mut file)
        .map_err(|error| format!("the download stopped: {error}"))?;
    drop(file);

    let image = image.to_string_lossy().into_owned();
    let sum = said("/usr/bin/shasum", &["-a", "256", &image])?;
    if listed(&sums, name) != sum.split_whitespace().next().map(str::to_owned) {
        return Err("the download does not match its checksum".to_owned());
    }
    let mount = folder.join("image").to_string_lossy().into_owned();
    said(
        "/usr/bin/hdiutil",
        &[
            "attach",
            "-quiet",
            "-nobrowse",
            "-readonly",
            "-mountpoint",
            &mount,
            &image,
        ],
    )?;
    let _ = std::fs::remove_dir_all(&work.new);
    let new = work.new.to_string_lossy().into_owned();
    said("/usr/bin/ditto", &[&format!("{mount}/CodeNib.app"), &new])?;
    verify(&new, team, &found.version)?;
    work.kept = true;
    Ok(())
}

/// What the new app must be signed as: by Apple's word, this same developer.
fn requirement(team: &str) -> String {
    format!(
        "=anchor apple generic and identifier \"ai.codenib.desktop\" \
         and certificate leaf[subject.OU] = \"{team}\""
    )
}

fn verify(new: &str, team: &str, version: &str) -> Result<(), String> {
    said(
        "/usr/bin/codesign",
        &[
            "--verify",
            "--deep",
            "--strict",
            "-R",
            &requirement(team),
            new,
        ],
    )
    .map_err(|why| format!("the new version is not signed by CodeNib's developer: {why}"))?;
    said("/usr/sbin/spctl", &["--assess", "--type", "execute", new])
        .map_err(|why| format!("Apple has not cleared the new version: {why}"))?;
    let info = format!("{new}/Contents/Info.plist");
    let own = said(
        "/usr/libexec/PlistBuddy",
        &["-c", "Print :CFBundleShortVersionString", &info],
    )?;
    if own.trim() != version {
        return Err(format!(
            "the release says {version}, but holds {}",
            own.trim()
        ));
    }
    Ok(())
}

/// Takes the app's place once it has quit, and opens it. The old one is put
/// back if the new one cannot be moved there.
const SWAP: &str = r#"
while kill -0 "$1" 2>/dev/null; do sleep 0.2; done
old="$2.old"
rm -rf "$old"
if mv "$2" "$old"; then
  if mv "$3" "$2"; then rm -rf "$old"; else mv "$old" "$2"; fi
fi
[ -n "$4" ] || open "$2"
"#;

fn swap(pid: u32, app: &Path, new: &Path, quiet: bool) -> Result<std::process::Child, String> {
    use std::os::unix::process::CommandExt;
    Command::new("/bin/sh")
        .args(["-c", SWAP, "sh", &pid.to_string()])
        .arg(app)
        .arg(new)
        .arg(if quiet { "quiet" } else { "" })
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        // Quitting the app must not take this with it.
        .process_group(0)
        .spawn()
        .map_err(|error| error.to_string())
}

/// Have the version that waits take over when this one has quit.
pub fn take_over(app: &Path) -> Result<(), String> {
    let new = waiting(app);
    if !new.is_dir() {
        return Err("no new version is waiting".to_owned());
    }
    swap(std::process::id(), app, &new, false).map(|_| ())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn release(tag: &str, prerelease: bool) -> Value {
        let base = format!("{FILES}{tag}");
        json!({
            "tag_name": tag, "draft": false, "prerelease": prerelease,
            "html_url": format!("https://github.com/sysevol-ai/CodeNib/releases/tag/{tag}"),
            "assets": [
                {"browser_download_url": format!("{base}/CodeNib.dmg")},
                {"browser_download_url": format!("{base}/SHA256SUMS")},
            ],
        })
    }

    #[test]
    fn finds_the_newest_finished_release() {
        let list = json!([
            release("v9.0.0", false),
            release("desktop-v0.9.0", false),
            release("desktop-v0.10.0", false),
            release("desktop-v0.11.0", true),
            release("desktop-v1.x", false),
        ]);
        assert_eq!(newest(&list, "0.1.0", false).unwrap().version, "0.10.0");
        assert_eq!(newest(&list, "0.10.0", false), None);
        assert_eq!(
            newest(&json!({"message": "rate limited"}), "0.1.0", false),
            None
        );
        // Without a developer's signature every release is a pre-release.
        assert_eq!(newest(&list, "0.10.0", true).unwrap().version, "0.11.0");
        assert_eq!(newest(&list, "0.11.0", true), None);
    }

    #[test]
    fn a_beta_leads_to_the_next_and_then_to_the_version() {
        let mut list = vec![
            release("desktop-v0.9.0", false),
            release("desktop-v1.0.0-beta.2", true),
            release("desktop-v1.0.0-beta.10", true),
            release("desktop-v1.0.0-rc", true),
        ];
        let found = |list: &[Value], current| {
            newest(&json!(list), current, false).map(|found| found.version)
        };
        assert_eq!(
            found(&list, "1.0.0-beta.1").as_deref(),
            Some("1.0.0-beta.10")
        );
        assert_eq!(found(&list, "1.0.0-beta.10"), None);
        // Who runs a finished version is not offered a beta.
        assert_eq!(found(&list, "0.9.0"), None);
        list.push(release("desktop-v1.0.0", false));
        assert_eq!(found(&list, "1.0.0-beta.10").as_deref(), Some("1.0.0"));
        assert_eq!(found(&list, "1.0.0"), None);
    }

    #[test]
    fn takes_files_only_from_the_project_s_releases() {
        let mut one = release("desktop-v2.0.0", false);
        one["assets"][0]["browser_download_url"] = json!("https://example.com/CodeNib.dmg");
        assert_eq!(newest(&json!([one]), "0.1.0", true), None);
    }

    #[test]
    fn a_build_signed_by_no_one_has_no_developer() {
        let signed = "Identifier=ai.codenib.desktop\nTeamIdentifier=AB12CD34EF\n";
        assert_eq!(team_in(signed).as_deref(), Some("AB12CD34EF"));
        assert_eq!(team_in("Signature=adhoc\nTeamIdentifier=not set\n"), None);
        assert!(requirement("AB12CD34EF").ends_with("= \"AB12CD34EF\""));
    }

    #[test]
    fn reads_the_checksum_of_the_file_named() {
        let sum = "a".repeat(64);
        let sums = format!("{}  other.dmg\n{sum}  CodeNib.dmg\n", "b".repeat(64));
        assert_eq!(listed(&sums, "CodeNib.dmg"), Some(sum));
        assert_eq!(listed(&sums, "Nib.dmg"), None);
    }

    #[test]
    fn the_new_app_takes_over_once_the_old_one_quit() {
        let folder = std::env::temp_dir().join(format!("codenib-swap-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&folder);
        let app = folder.join("Code Nib.app");
        for (place, words) in [(&app, "old"), (&waiting(&app), "new")] {
            std::fs::create_dir_all(place).unwrap();
            std::fs::write(place.join("it"), words).unwrap();
        }
        let mut running = Command::new("sleep").arg("30").spawn().unwrap();
        let mut swapping = swap(running.id(), &app, &waiting(&app), true).unwrap();
        std::thread::sleep(Duration::from_millis(600));
        assert_eq!(std::fs::read_to_string(app.join("it")).unwrap(), "old");

        running.kill().unwrap();
        running.wait().unwrap();
        assert!(swapping.wait().unwrap().success());
        assert_eq!(std::fs::read_to_string(app.join("it")).unwrap(), "new");
        assert_eq!(std::fs::read_dir(&folder).unwrap().count(), 1);
        std::fs::remove_dir_all(&folder).unwrap();
    }

    /// On a signed and notarized build, in the workflow that makes one.
    #[test]
    #[ignore = "needs CODENIB_SIGNED_APP, a notarized CodeNib.app"]
    fn takes_only_an_app_of_the_same_developer() {
        let app = std::env::var("CODENIB_SIGNED_APP").unwrap();
        let version = env!("CARGO_PKG_VERSION");
        let team = team_of(Path::new(&app)).expect("the app names its developer");

        verify(&app, &team, version).unwrap();
        assert!(verify(&app, "AB12CD34EF", version).is_err());
        assert!(verify(&app, &team, "999.0.0").is_err());
    }
}
