// Stands in for the Tauri bridge when the window runs in a browser for checks.
// window.__MOCK_REPOS__ = [{ path, name, port, session }] names real
// `codenib wiki` services; `api` goes through tools/preview.py's proxy.
(() => {
  const repos = (window.__MOCK_REPOS__ || []).map((r) => ({
    path: r.path,
    name: r.name,
    home: !!r.home,
    id: r.id || null,
    analysis: true,
    generate: false,
    writer: r.writer || null,
    remote: r.remote || null,
    // startDelayMs: the service is still starting for that long, as on a cold launch.
    status: r.startDelayMs ? "starting" : "ready",
    error: "",
    line: "",
    port: r.port,
    session: r.session,
    clones: r.clones || [],
    no_git: !!r.no_git,
    part_of: r.part_of || null,
    startDelayMs: r.startDelayMs || 0,
  }));
  // localStorage "codenib.mock-saved" = [path]: projects of the app that did not
  // open yet when it came back; each is another copy of the first, or a project
  // of its own where it is { path, name, id }.
  for (const saved of JSON.parse(localStorage.getItem("codenib.mock-saved") || "[]"))
    repos.push({
      ...repos[0],
      ...(saved.path ? { remote: null, ...saved } : { path: saved }),
      clones: [],
      status: "stopped",
      port: undefined,
      session: undefined,
    });
  const handlers = {};
  const usage = (window.__USAGE__ = Object.assign({ enabled: false, since: null, days: {} }, window.__MOCK_USAGE__ || {}));
  const usageStatus = () => ({
    enabled: usage.enabled,
    path: "/Users/me/Library/Application Support/ai.codenib.desktop/usage.json",
    since: usage.since,
    days: Object.keys(usage.days).length,
  });
  const emit = (event, payload) => (handlers[event] || []).forEach((h) => h({ payload }));
  for (const r of repos)
    if (r.startDelayMs)
      setTimeout(() => {
        r.status = "ready";
        emit("codenib://status", view(r));
      }, r.startDelayMs);
  // What the menu bar sends.
  window.__MENU__ = (id) => emit("codenib://menu", id);
  const view = (r) => ({
    path: r.path,
    name: r.remote || r.name,
    home: !!r.home,
    id: r.id || null,
    host: r.path.startsWith("/") ? "This Mac" : r.path.split(":")[0],
    alias: r.path.startsWith("/") ? null : r.path.split(":")[0],
    clones: r.clones || [],
    analysis: r.analysis,
    generate: !!r.writer,
    writer: r.writer || null,
    remote: r.remote || null,
    no_git: !!r.no_git,
    part_of: r.part_of || null,
    status: r.status,
    error: r.error,
    line: r.line,
  });
  // Accounts: window.__MOCK_ACCOUNTS__ may override any of these.
  const accounts = Object.assign(
    {
      agents: [
        { id: "claude-code", name: "Claude Code", installed: true, signed_in: true, detail: "Claude Max plan", path: "/usr/local/bin/claude", install: "curl -fsSL https://claude.ai/install.sh | bash", docs: "https://code.claude.com/docs/en/setup" },
        { id: "codex", name: "Codex", installed: false, signed_in: false, detail: null, path: null, install: "npm install -g @openai/codex", docs: "https://developers.openai.com/codex/cli" },
        { id: "antigravity", name: "Antigravity", installed: false, signed_in: false, detail: null, path: null, install: "curl -fsSL https://antigravity.google/cli/install.sh | bash", docs: "https://antigravity.google/docs/getting-started/" },
      ],
      github: { signed_in: true, login: "octocat", name: "The Octocat", source: "git", device_sign_in: false, problem: null },
      mine: [
        { full_name: "octocat/Hello-World", description: "My first repository on GitHub!", private: false, pushed_at: "2026-11-20T10:00:00Z", language: null },
        { full_name: "octocat/private-notes", description: "Notes", private: true, pushed_at: "2026-11-24T10:00:00Z", language: "Python" },
      ],
    },
    window.__MOCK_ACCOUNTS__ || {},
  );
  // Checkouts and hosts: window.__MOCK_CHECKOUTS__ = { repoPath: [CheckoutView] },
  // __MOCK_CHANGES__ = { checkoutKey: Changes }, __MOCK_HOSTS__ = [HostView].
  const checkouts = window.__MOCK_CHECKOUTS__ || {};
  const changes = window.__MOCK_CHANGES__ || {};
  // localStorage "codenib.mock-away" = an alias: that machine does not answer.
  const away = localStorage.getItem("codenib.mock-away");
  // localStorage "codenib.mock-hosts" = [HostView]: other machines than those.
  const hosts = (JSON.parse(localStorage.getItem("codenib.mock-hosts") || "null") || window.__MOCK_HOSTS__ || []).map((h) => (h.alias === away ? { ...h, reachable: false } : h));
  const sourceOf = (repo) => ({ key: repo, host: "This Mac", alias: null, path: repo, branch: "main", head: "e9a8857f193c", kind: "source", task: null, dirty: 0, clone: repo, error: null });
  const taskTrees = {};
  // Open a project just added: with a real service, if there is one for it.
  const serve = (added) => {
    // window.__MOCK_SERVICES__ = { path: {port, session, no_git} }: real
    // services of projects that are not open yet.
    const service = (window.__MOCK_SERVICES__ || {})[added.path];
    if (!service) return false;
    Object.assign(added, service);
    setTimeout(() => {
      added.status = "ready";
      emit("codenib://status", view(added));
    }, 200);
    return true;
  };
  const placing = {};
  const commands = {
    // With the worktrees of its tasks, as `git worktree list` would have them.
    checkouts: ({ repo }) => [
      ...(checkouts[repo] || [sourceOf(repo)]),
      ...Object.values(taskTrees[repo] || {}).map((t) => ({ ...sourceOf(repo), key: t.worktree, path: t.worktree, branch: t.branch, kind: "task", task: t.id })),
    ],
    checkout_changes: ({ checkout }) =>
      changes[checkout] || { need_fetch: false, merge_base: "", patch: "", truncated: false, files: [], moved: [] },
    fetch_checkout: () => null,
    add_worktree: ({ repo, branch }) => {
      const key = `/Users/me/CodeNib/worktrees/${branch.replace(/\//g, "-")}`;
      (checkouts[repo] = checkouts[repo] || [sourceOf(repo)]).push({ ...sourceOf(repo), key, path: key, branch, kind: "worktree" });
      return key;
    },
    remove_worktree: ({ repo, checkout }) => {
      checkouts[repo] = (checkouts[repo] || []).filter((c) => c.key !== checkout);
      return null;
    },
    open_terminal: () => null,
    set_wiki_source: ({ repo }) => view(repos.find((r) => r.path === repo)),
    hosts: () => hosts.map((h) => ({ ...h, probed: false })),
    probe_host: ({ alias }) => hosts.find((h) => h.alias === alias) || { alias, added: false, codenib_command: null, probed: true, reachable: false, error: "ssh: Could not resolve hostname", version: null, git: false, agents: [] },
    add_host: ({ alias }) => {
      const h = hosts.find((x) => x.alias === alias);
      if (h) h.added = true;
      return hosts;
    },
    remove_host: ({ alias }) => {
      const h = hosts.find((x) => x.alias === alias);
      if (h) h.added = false;
      return hosts;
    },
    install_codenib_on_host: async ({ alias }) => {
      await new Promise((r) => setTimeout(r, 400));
      // window.__MOCK_NO_INSTALL__ = "…": it stops, with this for its log.
      if (window.__MOCK_NO_INSTALL__) return { ok: false, log: window.__MOCK_NO_INSTALL__, from_app: true };
      Object.assign(hosts.find((h) => h.alias === alias), { version: "codenib 0.2.7", outdated: false });
      return { ok: true, log: "", from_app: true };
    },
    // Folders on a host, as the listing script would answer: the subfolders
    // of the typed path's parent whose names start with its last part.
    list_host_folders: ({ dir }) => {
      const tree = window.__MOCK_FOLDERS__ || { home: "/home/dev", folders: [], git: [] };
      const at = !dir || dir === "~" ? tree.home : dir.replace(/^~\//, `${tree.home}/`);
      const entries = tree.folders
        .filter((f) => f.startsWith(`${at}/`) && !f.slice(at.length + 1).includes("/"))
        .map((f) => [f.slice(at.length + 1), tree.git.includes(f)]);
      if (tree.git.includes(at)) entries.push([".git", false]);
      return { dir: at, entries };
    },
    setup_status: () => ({ codenib: "/Applications/CodeNib.app/Contents/Resources/python/bin/python3.12", version: "codenib 0.2.7", bundled: true, herdr: window.__MOCK_HERDR__ ?? "/opt/homebrew/bin/herdr" }),
    open_in_herdr: () => null,
    repositories: () => repos.map(view),
    // window.__MOCK_HOME__ = { path, port, session }: the app's own project.
    open_home: () => {
      let own = repos.find((r) => r.home);
      if (!own) repos.push((own = { ...window.__MOCK_HOME__, name: "CodeNib", home: true, status: "ready", error: "", line: "" }));
      return view(own);
    },
    shows_repository: () => null,
    launch_repository: () => window.__MOCK_OPEN_REPO__ ?? null,
    pick_folder: () => window.__MOCK_PICK__ || null,
    // window.__MOCK_NO_START__ = "why": one that is closed does not open.
    start_repository: ({ path }) => {
      const r = repos.find((x) => x.path === path);
      if (r.status === "stopped" || r.status === "failed") {
        (window.__STARTED__ = window.__STARTED__ || []).push(path);
        Object.assign(r, { status: "starting", error: "" });
        if (window.__MOCK_NO_START__)
          setTimeout(() => {
            Object.assign(r, { status: "failed", error: window.__MOCK_NO_START__ });
            emit("codenib://status", view(r));
          }, 300);
        else serve(r);
      }
      return view(r);
    },
    restart_repository: ({ path }) => view(repos.find((r) => r.path === path)),
    add_repository: ({ path: typed }) => {
      const asked = typed.replace(/^~(?=\/)/, "/Users/me");
      // window.__MOCK_PARTS__ = { folder: top }: a folder of a repository.
      const path = (window.__MOCK_PARTS__ || {})[asked] || asked;
      const part = path === asked ? null : asked;
      const known = repos.find((r) => r.path === path);
      if (known) return { ...view(known), joined: null, part };
      const added = { path, name: path.split("/").pop(), generate: false, status: "starting", error: "", line: "Auto preset: graph" };
      repos.push(added);
      if (serve(added)) return { ...view(added), joined: null, part };
      setTimeout(() => emit("codenib://progress", { repo: path, line: "Views:" }), 200);
      setTimeout(() => emit("codenib://progress", { repo: path, line: "  bm25           fresh (0.41s)" }), 400);
      return { ...view(added), joined: null, part };
    },
    identify_repository: ({ path }) => view(repos.find((r) => r.path === path)),
    open_clone: ({ repo, clone }) => {
      const main = repos.find((r) => r.path === repo);
      let there = repos.find((r) => r.path === clone);
      if (!there) {
        repos.push((there = { path: clone, name: main.name, id: main.id, remote: main.remote, status: "starting", error: "", line: "" }));
        serve(there);
      }
      return view(there);
    },
    // window.__MOCK_REFUSED__ = "access" | "network": the machine cannot
    // clone it. window.__MOCK_PLACE_MS__: how long each step takes.
    place_project: async ({ run, alias, folder, repo, slug, copy, fresh }) => {
      const mine = (placing[run] = { on: true });
      const at = folder.replace(/^~(?=\/)/, alias ? "/home/dev" : "/Users/me");
      const clone = alias ? `${alias}:${at}` : at;
      const main = repos.find((r) => r.path === repo) || (fresh ? { name: folder.split("/").pop(), id: `path:${clone}`, clones: [] } : { name: slug.split("/").pop(), id: `github.com/${slug.toLowerCase()}`, remote: slug, clones: [] });
      const ended = (project, refused = null) => ({ project, refused, copy: !!repo && repo.startsWith("/") });
      window.__PLACED__ = { alias, folder, repo, slug, copy, fresh };
      for (const [step, percent] of fresh ? [["connect", null]] : [["connect", null], ["receive", 12], ["receive", 62], ["receive", 100], ["unpack", null]]) {
        emit("codenib://placing", { run, step, percent });
        await new Promise((r) => setTimeout(r, window.__MOCK_PLACE_MS__ || 150));
        if (!mine.on) return ended(null);
        if (alias && !copy && !fresh && window.__MOCK_REFUSED__) return ended(null, window.__MOCK_REFUSED__);
      }
      if (folder.includes("/full")) throw `${folder} on ${alias || "This Mac"} has other files in it. Choose another folder`;
      const host = hosts.find((h) => h.alias === alias);
      if (host) host.added = true;
      main.clones = [...(main.clones || []), clone];
      if (repo) return ended(commands.open_clone({ repo, clone }));
      const there = { ...main, path: clone, clones: [], status: "starting", error: "", line: "" };
      repos.push(there);
      serve(there);
      return ended(view(there));
    },
    stop_placing: ({ run }) => (placing[run] && (placing[run].on = false)) || null,
    agent_on_host: (asked) => (window.__ON_HOST__ = asked) && null,
    // The folder is a real one, so git is really started in it.
    start_git: async ({ path }) => {
      const answer = await fetch("/__start-git", { method: "POST" });
      if (!answer.ok) throw "git did not start";
      const kept = repos.find((r) => r.path === path);
      kept.no_git = false;
      return view(kept);
    },
    remove_repository: ({ path }) => {
      const i = repos.findIndex((r) => r.path === path);
      if (i >= 0) repos.splice(i, 1);
      return null;
    },
    arrange_repositories: ({ paths }) => {
      const named = repos.filter((r) => paths.includes(r.path)).sort((a, b) => paths.indexOf(a.path) - paths.indexOf(b.path));
      repos.forEach((r, i) => paths.includes(r.path) && (repos[i] = named.shift()));
      window.__ARRANGED__ = repos.map((r) => r.path);
      return null;
    },
    open_external: ({ url }) => (window.__OPENED__ = url) && null,
    about_app: () => ({ version: "0.1.0", system: "15.1", last_error: window.__LAST_ERROR__ || null }),
    update_check: () => window.__UPDATE__ || null,
    update_prepare: () => new Promise((done) => setTimeout(() => done(null), 400)),
    update_restart: () => (window.__RESTARTED__ = true) && null,
    agents_status: () => accounts.agents,
    agent_sign_in: () => null,
    agent_install: () => null,
    github_status: () => accounts.github,
    github_use_token: ({ token }) => {
      if (!token.startsWith("ghp_")) throw "GitHub rejected this token (it may have expired or been revoked)";
      accounts.github = { signed_in: true, login: "octocat", name: null, source: "codenib", device_sign_in: false, problem: null };
      return accounts.github;
    },
    github_sign_out: () => (accounts.github = { signed_in: false, login: null, name: null, source: null, device_sign_in: false, problem: null }),
    github_device_start: () => { throw "GitHub sign-in is not configured in this build"; },
    github_device_wait: () => accounts.github,
    github_device_cancel: () => null,
    github_repositories: () => {
      if (!accounts.github.signed_in) throw "Sign in to GitHub to list your repositories";
      return accounts.mine;
    },
    github_lookup: ({ input }) => {
      const m = /([\w.-]+)\/([\w.-]+?)(\.git)?\/?$/.exec(input.trim().replace(/^https?:\/\/github\.com\//, ""));
      if (!m) throw "Enter a GitHub repository as owner/repo or its github.com address";
      const slug = `${m[1]}/${m[2]}`;
      if (slug === "acme/vault") throw "acme/vault was not found. If it is private, sign in to GitHub first";
      const known = accounts.mine.find((r) => r.full_name === slug);
      return {
        repository: known || { full_name: slug, description: null, private: false, pushed_at: null, language: null },
        destination: `/Users/me/CodeNib/${slug}`,
        present: false,
      };
    },
    clone_repository: async ({ input }) => {
      for (const line of ["Cloning into '/Users/me/CodeNib/x'...", "Receiving objects:  52% (120/230)", "Resolving deltas: 100% (80/80), done."]) {
        emit("codenib://clone", { slug: input, line });
        await new Promise((r) => setTimeout(r, 150));
      }
      return window.__MOCK_CLONE_TO__ || `/Users/me/CodeNib/${input}`;
    },
    show_in_finder: () => null,
    // The usage log, kept in memory: window.__USAGE__ shows what was counted.
    usage_status: () => usageStatus(),
    usage_set: ({ enabled, day }) => {
      usage.enabled = enabled;
      if (enabled && !usage.since) usage.since = day;
      return usageStatus();
    },
    usage_record: ({ day, event }) => {
      if (!usage.enabled) return null;
      const counts = (usage.days[day] = usage.days[day] || {});
      counts[event] = (counts[event] || 0) + 1;
      return null;
    },
    usage_reveal: () => null,
    usage_clear: () => {
      Object.assign(usage, { enabled: false, since: null, days: {} });
      return usageStatus();
    },
    api: async ({ repo, method, path, body }) => {
      const r = repos.find((x) => x.path === repo);
      if (!r || !r.port) throw new Error("stopped: this repository is not open");
      // window.__MOCK_BUSY__ = n: the next n Wiki listings answer 503, as a
      // cold open does while it writes the Overview.
      if (window.__MOCK_BUSY__ > 0 && /\/wiki$/.test(path)) {
        window.__MOCK_BUSY__--;
        throw "HTTP 503: This Wiki page is still being prepared. Retrying shortly.";
      }
      // While a project opens, its threads are listed before one is started and
      // its documents come seconds later.
      const early = localStorage.getItem("codenib.mock-early");
      if (early && /\/wiki$/.test(path)) await new Promise((done) => setTimeout(done, 6000));
      // window.__MOCK_HOLD__ = "POST .*/tasks$": what matches gets no answer
      // until that is cleared, as from a project that is slow to answer.
      const line = `${method} ${path}`;
      if (window.__MOCK_HOLD__ && new RegExp(window.__MOCK_HOLD__).test(line)) {
        (window.__HELD__ = window.__HELD__ || []).push(line);
        while (window.__MOCK_HOLD__) await new Promise((done) => setTimeout(done, 100));
      }
      // window.__MOCK_FAIL__ = "POST .*/pictures$": what matches is lost on its
      // way, as when a machine's connection drops.
      if (window.__MOCK_FAIL__ && new RegExp(window.__MOCK_FAIL__).test(line)) {
        window.__FAILED__ = (window.__FAILED__ || 0) + 1;
        throw "The connection was lost";
      }
      // localStorage "codenib.mock-answers" = { "GET .*/doc-updates$": {...} }:
      // what matches is answered with that, for a page whose data no stand-in
      // agent makes. { "__error": "why" } is a service that could not, and
      // { "__held": true } one that is still at it.
      for (const [asked, answer] of Object.entries(JSON.parse(localStorage.getItem("codenib.mock-answers") || "{}")))
        if (new RegExp(asked).test(line)) {
          if (answer.__error) throw answer.__error;
          if (answer.__held) await new Promise(() => {});
          return answer;
        }
      const response = await fetch(`/__proxy/${r.port}${path}`, {
        method,
        headers: { "Content-Type": "application/json", "X-CodeNib-Session": r.session },
        body: body == null ? undefined : JSON.stringify(body),
      });
      const text = await response.text();
      if (!response.ok) {
        let detail = text;
        try {
          detail = JSON.parse(text).detail ?? text;
        } catch {}
        throw `HTTP ${response.status}: ${typeof detail === "string" ? detail : JSON.stringify(detail)}`;
      }
      const answer = text ? JSON.parse(text) : null;
      if (early && method === "GET" && /\/annotations$/.test(path) && !window.__EARLY__) {
        window.__EARLY__ = true;
        return { ...answer, tasks: [] };
      }
      if (Array.isArray(answer?.tasks))
        taskTrees[repo] = Object.fromEntries(answer.tasks.filter((t) => t.worktree && t.branch).map((t) => [t.id, t]));
      return answer;
    },
  };
  window.__TAURI__ = {
    core: {
      invoke: async (cmd, args) => {
        const command = commands[cmd];
        if (!command) throw new Error(`no mock for ${cmd}`);
        return command(args || {});
      },
    },
    event: {
      listen: async (event, handler) => {
        (handlers[event] = handlers[event] || []).push(handler);
        return () => (handlers[event] = handlers[event].filter((h) => h !== handler));
      },
    },
  };
  window.__MOCK_EMIT__ = emit;
})();
