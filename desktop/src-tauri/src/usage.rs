// SPDX-FileCopyrightText: 2026 CodeNib Contributors
//
// SPDX-License-Identifier: Apache-2.0

//! A usage log the person can turn on: how many times each kind of view or
//! action was used, per day.
//!
//! It is off until turned on in Accounts, stays in the app's own folder and is
//! never sent anywhere; the person shares the file themselves if they want to.
//! It can hold only the event names in [`EVENTS`] and counts: no repository
//! names, paths, code or text, whatever the window asks to record.

use std::collections::BTreeMap;
use std::path::Path;
use std::sync::Mutex;

use serde::{Deserialize, Serialize};

/// Every name the log can hold. Anything else is ignored.
pub const EVENTS: &[&str] = &[
    // The window was opened, or came back after a while away.
    "app.open",
    "app.active",
    // Views, by kind; `.checkout` when it shows another checkout than the source.
    "view.home",
    "view.inbox",
    "view.page",
    "view.page.checkout",
    "view.files",
    "view.files.checkout",
    "view.map",
    "view.impact",
    "view.walkthrough",
    "view.review",
    "view.revision",
    // Notes, questions and changes asked on a page, and what became of them.
    "note.add",
    "task.question",
    "task.change",
    "task.request",
    "task.followup",
    "task.accept",
    "task.reject",
    // History: a past session or commit read whole.
    "history.record",
    // Repositories added.
    "repo.add",
];

/// The most distinct days the log keeps; older ones are dropped first.
const MAX_DAYS: usize = 400;

static WRITE: Mutex<()> = Mutex::new(());

#[derive(Default, Serialize, Deserialize)]
struct Log {
    #[serde(default)]
    enabled: bool,
    /// The day it was turned on.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    since: Option<String>,
    /// Day (`YYYY-MM-DD`, the Mac's own calendar) -> event -> count.
    #[serde(default)]
    days: BTreeMap<String, BTreeMap<String, u64>>,
}

#[derive(Serialize)]
pub struct Status {
    enabled: bool,
    path: Option<String>,
    since: Option<String>,
    /// Days with anything recorded.
    days: usize,
}

fn load(path: &Path) -> Log {
    std::fs::read(path)
        .ok()
        .and_then(|bytes| serde_json::from_slice(&bytes).ok())
        .unwrap_or_default()
}

fn save(path: &Path, log: &Log) -> Result<(), String> {
    if let Some(folder) = path.parent() {
        std::fs::create_dir_all(folder).map_err(|e| e.to_string())?;
    }
    let bytes = serde_json::to_vec_pretty(log).map_err(|e| e.to_string())?;
    let tmp = path.with_extension(format!("json.{}.tmp", std::process::id()));
    std::fs::write(&tmp, bytes).map_err(|e| e.to_string())?;
    std::fs::rename(&tmp, path).map_err(|e| e.to_string())
}

/// `YYYY-MM-DD`, digits where digits belong.
fn valid_day(day: &str) -> bool {
    let b = day.as_bytes();
    b.len() == 10
        && b.iter().enumerate().all(|(i, c)| match i {
            4 | 7 => *c == b'-',
            _ => c.is_ascii_digit(),
        })
}

fn status_of(path: &Path, log: &Log) -> Status {
    Status {
        enabled: log.enabled,
        path: Some(path.to_string_lossy().into_owned()),
        since: log.since.clone(),
        days: log.days.len(),
    }
}

/// Count one event for `day`, when the log is on and the event is one of [`EVENTS`].
pub fn record(path: &Path, day: &str, event: &str) -> Result<(), String> {
    if !valid_day(day) || !EVENTS.contains(&event) {
        return Ok(());
    }
    let _guard = WRITE.lock().map_err(|e| e.to_string())?;
    let mut log = load(path);
    if !log.enabled {
        return Ok(());
    }
    let count = log
        .days
        .entry(day.to_owned())
        .or_default()
        .entry(event.to_owned())
        .or_insert(0);
    *count = count.saturating_add(1);
    while log.days.len() > MAX_DAYS {
        let oldest = log.days.keys().next().cloned();
        match oldest {
            Some(key) => log.days.remove(&key),
            None => break,
        };
    }
    save(path, &log)
}

/// Turn the log on or off; `day` is today, kept as the day it was turned on.
pub fn set(path: &Path, enabled: bool, day: &str) -> Result<Status, String> {
    let _guard = WRITE.lock().map_err(|e| e.to_string())?;
    let mut log = load(path);
    log.enabled = enabled;
    if enabled && log.since.is_none() && valid_day(day) {
        log.since = Some(day.to_owned());
    }
    save(path, &log)?;
    Ok(status_of(path, &log))
}

/// Delete the log, which also turns it off.
pub fn clear(path: &Path) -> Result<Status, String> {
    let _guard = WRITE.lock().map_err(|e| e.to_string())?;
    match std::fs::remove_file(path) {
        Ok(()) => {}
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(e.to_string()),
    }
    Ok(status_of(path, &Log::default()))
}

/// The log's state; an unreadable file counts as off and empty.
pub fn status(path: &Path) -> Status {
    status_of(path, &load(path))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn temp() -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "codenib-usage-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        dir.join("usage.json")
    }

    #[test]
    fn records_nothing_until_turned_on() {
        let path = temp();
        record(&path, "2026-12-08", "view.page").unwrap();
        assert!(!path.exists());
        let status = set(&path, true, "2026-12-08").unwrap();
        assert!(status.enabled);
        assert_eq!(status.since.as_deref(), Some("2026-12-08"));
        record(&path, "2026-12-08", "view.page").unwrap();
        record(&path, "2026-12-08", "view.page").unwrap();
        record(&path, "2026-12-09", "history.record").unwrap();
        let log = load(&path);
        assert_eq!(log.days["2026-12-08"]["view.page"], 2);
        assert_eq!(log.days["2026-12-09"]["history.record"], 1);
        set(&path, false, "2026-12-10").unwrap();
        record(&path, "2026-12-10", "view.page").unwrap();
        assert!(!load(&path).days.contains_key("2026-12-10"));
        let _ = std::fs::remove_dir_all(path.parent().unwrap());
    }

    #[test]
    fn holds_only_known_events_and_real_days() {
        let path = temp();
        set(&path, true, "2026-12-08").unwrap();
        for event in ["/Users/me/secret-repo", "view.page /tmp", "", "VIEW.PAGE"] {
            record(&path, "2026-12-08", event).unwrap();
        }
        for day in ["2026-12-8", "yesterday", "2026/12/08", "../../etc"] {
            record(&path, day, "view.page").unwrap();
        }
        let text = std::fs::read_to_string(&path).unwrap();
        assert!(load(&path).days.is_empty(), "{text}");
        let _ = std::fs::remove_dir_all(path.parent().unwrap());
    }

    #[test]
    fn keeps_the_since_day_and_clearing_deletes_the_file() {
        let path = temp();
        set(&path, true, "2026-12-08").unwrap();
        let again = set(&path, true, "2026-12-20").unwrap();
        assert_eq!(again.since.as_deref(), Some("2026-12-08"));
        let cleared = clear(&path).unwrap();
        assert!(!cleared.enabled && cleared.days == 0);
        assert!(!path.exists());
        let _ = std::fs::remove_dir_all(path.parent().unwrap());
    }

    #[test]
    fn drops_the_oldest_days_past_the_limit() {
        let path = temp();
        set(&path, true, "2020-01-01").unwrap();
        let mut log = load(&path);
        for i in 0..MAX_DAYS {
            let day = format!("{:04}-01-01", 1000 + i);
            log.days
                .entry(day)
                .or_default()
                .insert("app.open".into(), 1);
        }
        save(&path, &log).unwrap();
        record(&path, "2999-01-01", "app.open").unwrap();
        let log = load(&path);
        assert_eq!(log.days.len(), MAX_DAYS);
        assert!(!log.days.contains_key("1000-01-01"));
        assert!(log.days.contains_key("2999-01-01"));
        let _ = std::fs::remove_dir_all(path.parent().unwrap());
    }
}
