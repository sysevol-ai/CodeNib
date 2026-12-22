//! What the person's own terminal has set: the search path, and how the
//! network is reached.
//!
//! An app opened from the Dock starts with neither. Version managers and
//! proxies are usually set in `.zshrc`, which only an interactive shell
//! reads, so the shell is asked as a terminal would start it. A `.zshrc` that
//! waits for something must not hold the app up: after `PATIENCE` the plain
//! login shell is asked instead. No Tauri, so its tests run anywhere.

use std::io::Read;
use std::process::{Command, Stdio};
use std::sync::{mpsc, OnceLock};
use std::thread;
use std::time::Duration;

/// How the network is reached. Keys and endpoints stay in the person's shell:
/// they decide which account pays, and CodeNib uses the agent's own sign-in.
const NETWORK: [&str; 10] = [
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "https_proxy",
    "http_proxy",
    "all_proxy",
    "no_proxy",
    "NODE_EXTRA_CA_CERTS",
    "SSL_CERT_FILE",
];
/// CodeNib talks to its own services here; a proxy must never see that.
const OWN: [&str; 2] = ["127.0.0.1", "localhost"];
const MARK: &str = "codenib-terminal-env";
const PATIENCE: Duration = Duration::from_secs(6);

#[derive(Clone, Debug, Default, PartialEq)]
pub struct TerminalEnv {
    pub path: Option<String>,
    network: Vec<(String, String)>,
}

/// The terminal's environment, asked for once.
pub fn terminal() -> &'static TerminalEnv {
    static FOUND: OnceLock<TerminalEnv> = OnceLock::new();
    FOUND.get_or_init(|| {
        let shell = std::env::var("SHELL").unwrap_or_else(|_| "/bin/zsh".to_owned());
        ask(&shell, &["-i", "-l", "-c"], PATIENCE)
            .or_else(|| ask(&shell, &["-l", "-c"], PATIENCE))
            .unwrap_or_default()
    })
}

/// The network settings to start a command with. What the app itself was
/// started with comes first.
pub fn network() -> Vec<(String, String)> {
    let mut set = terminal().network.clone();
    for name in NETWORK {
        if let Ok(own) = std::env::var(name) {
            set.retain(|(known, _)| known != name);
            set.push((name.to_owned(), own));
        }
    }
    past_the_proxy(set)
}

/// With a proxy set, leave this Mac's own addresses out of it.
fn past_the_proxy(mut set: Vec<(String, String)>) -> Vec<(String, String)> {
    let proxied = set
        .iter()
        .any(|(name, _)| name.to_ascii_uppercase().ends_with("_PROXY") && !is_no_proxy(name));
    if !proxied {
        return set;
    }
    let said = set
        .iter()
        .find(|(name, value)| is_no_proxy(name) && !value.trim().is_empty())
        .map(|(_, value)| value.clone())
        .unwrap_or_default();
    let mut hosts: Vec<&str> = said
        .split(',')
        .map(str::trim)
        .filter(|h| !h.is_empty())
        .collect();
    for own in OWN {
        if !hosts.contains(&own) {
            hosts.push(own);
        }
    }
    let hosts = hosts.join(",");
    set.retain(|(name, _)| !is_no_proxy(name));
    set.push(("NO_PROXY".to_owned(), hosts.clone()));
    set.push(("no_proxy".to_owned(), hosts));
    set
}

fn is_no_proxy(name: &str) -> bool {
    name.eq_ignore_ascii_case("NO_PROXY")
}

fn ask(shell: &str, flags: &[&str], patience: Duration) -> Option<TerminalEnv> {
    // Words a .zshrc prints come before the mark; NUL ends each value.
    let mut script = format!("printf '%s\\0' {MARK} \"$PATH\"");
    for name in NETWORK {
        script.push_str(&format!(" \"${name}\""));
    }
    let mut child = Command::new(shell)
        .args(flags)
        .arg(&script)
        // Oh My Zsh would otherwise stop to ask about an update.
        .env("DISABLE_AUTO_UPDATE", "true")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    let mut stdout = child.stdout.take()?;
    let (send, receive) = mpsc::channel();
    // Reads apart from the wait: something the shell left running may hold
    // the pipe open after it.
    thread::spawn(move || {
        let mut all = Vec::new();
        let mut some = [0_u8; 4096];
        while let Ok(n) = stdout.read(&mut some) {
            if n == 0 {
                break;
            }
            all.extend_from_slice(&some[..n]);
            if let Some(found) = parse(&all) {
                let _ = send.send(found);
                return;
            }
        }
    });
    let found = receive.recv_timeout(patience).ok();
    let _ = child.kill();
    let _ = child.wait();
    found
}

/// The values after the mark, once all of them are there.
fn parse(output: &[u8]) -> Option<TerminalEnv> {
    let text = String::from_utf8_lossy(output);
    let (_, after) = text.split_once(&format!("{MARK}\0"))?;
    let values: Vec<&str> = after.split('\0').collect();
    // The last piece is what follows the last NUL.
    if values.len() < NETWORK.len() + 2 {
        return None;
    }
    let path = values[0].trim();
    Some(TerminalEnv {
        path: (!path.is_empty()).then(|| path.to_owned()),
        network: NETWORK
            .iter()
            .zip(&values[1..])
            .filter(|(_, value)| !value.is_empty())
            .map(|(name, value)| ((*name).to_owned(), (*value).to_owned()))
            .collect(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;
    use std::time::Instant;

    fn get<'a>(set: &'a [(String, String)], name: &str) -> Option<&'a str> {
        set.iter().find(|(n, _)| n == name).map(|(_, v)| v.as_str())
    }

    /// A shell whose start-up file is `rc`, then runs the script it is given.
    fn shell(name: &str, rc: &str) -> String {
        let path = std::env::temp_dir().join(format!("codenib-{}-{name}", std::process::id()));
        std::fs::write(
            &path,
            format!("#!/bin/sh\n{rc}\nfor last; do :; done\neval \"$last\"\n"),
        )
        .unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
        path.to_string_lossy().into_owned()
    }

    #[test]
    fn reads_what_the_start_up_file_sets() {
        let sh = shell(
            "sets",
            "echo Welcome back; PATH=/pyenv/shims:$PATH; HTTPS_PROXY=http://127.0.0.1:7890; ANTHROPIC_API_KEY=k",
        );
        let found = ask(&sh, &["-i", "-l", "-c"], Duration::from_secs(5)).unwrap();
        assert!(found.path.unwrap().starts_with("/pyenv/shims:"));
        assert_eq!(
            get(&found.network, "HTTPS_PROXY"),
            Some("http://127.0.0.1:7890")
        );
        assert!(!found.network.iter().any(|(name, _)| name.contains("KEY")));
        let _ = std::fs::remove_file(sh);
    }

    #[test]
    fn gives_up_on_a_start_up_file_that_waits() {
        let sh = shell("waits", "sleep 30");
        let began = Instant::now();
        assert_eq!(ask(&sh, &["-c"], Duration::from_millis(300)), None);
        assert!(began.elapsed() < Duration::from_secs(5));
        let _ = std::fs::remove_file(sh);
    }

    #[test]
    fn a_proxy_never_gets_the_apps_own_requests() {
        let pair = |n: &str, v: &str| (n.to_owned(), v.to_owned());
        let set = past_the_proxy(vec![
            pair("https_proxy", "http://p:1"),
            pair("no_proxy", "corp.example, localhost"),
        ]);
        assert_eq!(
            get(&set, "NO_PROXY"),
            Some("corp.example,localhost,127.0.0.1")
        );
        assert_eq!(get(&set, "no_proxy"), get(&set, "NO_PROXY"));
        assert_eq!(past_the_proxy(vec![]), vec![]);
        let certificates = vec![pair("SSL_CERT_FILE", "/c.pem")];
        assert_eq!(past_the_proxy(certificates.clone()), certificates);
    }
}
