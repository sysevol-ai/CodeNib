// Check that a board row's status, the place it names and the place a click
// opens all come from the same question, and that the versions of one card are
// one row until the person picks.
//
//   node --experimental-strip-types tools/inbox-check.mts
import {
  fileThreadRoots,
  goesOn,
  laneNeed,
  lanesOf,
  needing,
  recentThreads,
  taskNeed,
  taskPlace,
  taskTitle,
  type Anchor,
  type Annotation,
  type Task,
  takesMessages,
} from "../src/lib/model.ts";
import { outcomeOf, pageName, tookOf, tally, testsChanged, worksAlone } from "../src/lib/takes.ts";

let failures = 0;
function same(label: string, got: unknown, want: unknown) {
  if (JSON.stringify(got) === JSON.stringify(want)) return;
  failures++;
  console.error(`✗ ${label}\n    got  ${JSON.stringify(got)}\n    want ${JSON.stringify(want)}`);
}

const note = (id: string, kind: Annotation["kind"], status: string, on: Anchor, reply_to = "", text = id): Annotation => ({
  id,
  kind,
  text,
  author: kind === "answer" ? "agent" : "human",
  status,
  on,
  reply_to,
  task: "",
  created: "2026-12-07T15:03:45Z",
  updated: "2026-12-07T15:03:45Z",
});
const question = (id: string, inputs: string[], status: Task["status"] = "done"): Task => ({
  id,
  inputs,
  kind: "question",
  status,
  created: "2026-12-07T15:03:45Z",
  finished: "2026-12-07T15:04:15Z",
  error: "",
  results: [],
  progress: "",
});

// Two questions on two files of one repository, one on a document, and one on
// a page CodeNib wrote, which the app no longer shows. The page questions are
// listed first, as the notes store may list them.
const onTeam = { path: "agent/ext/agents/team.py", start_line: 1, end_line: 1 };
const onSwarm = { path: "agent/ext/agents/swarm.py", start_line: 86, end_line: 113 };
const annotations = [
  note("page-q", "question", "resolved", { page: "doc--docs-agent-team", quote: "The lead model" }),
  note("wiki-q", "question", "resolved", { page: "agent-team", quote: "The lead model" }),
  note("swarm-q", "question", "resolved", onSwarm),
  note("team-q", "question", "answered", onTeam, "", "我们这个team和swarm在代码上没有任何复用么"),
  note("team-a", "answer", "open", onTeam, "team-q"),
];
const team = question("T1", ["team-q"]);
const swarm = question("T2", ["swarm-q"]);
const page = question("T3", ["page-q"]);
const wiki = question("T6", ["wiki-q"]);

same("a file question opens its file", taskPlace(team, annotations), { kind: "file", file: onTeam.path, line: 1, end: 1 });
same("the other file's question opens its own file, at all its lines", taskPlace(swarm, annotations), {
  kind: "file",
  file: onSwarm.path,
  line: 86,
  end: 113,
});
same("a document's question opens the document", taskPlace(page, annotations), { kind: "page", page: "doc--docs-agent-team" });
same("a question on a page the app no longer shows opens nothing", taskPlace(wiki, annotations), { kind: "none" });
same("the new answer needs you", taskNeed(team, annotations), "needs");
same("a resolved question does not", taskNeed(swarm, annotations), "done");
same("the row's title is its own question", taskTitle(team, annotations), "我们这个team和swarm在代码上没有任何复用么");
same(
  "Files shows the open thread on that file only",
  fileThreadRoots(annotations, onTeam.path).map((a) => a.id),
  ["team-q"],
);
same("Files shows no thread for a resolved file question", fileThreadRoots(annotations, onSwarm.path), []);

// A task's title and place follow its own first input, not whichever of its
// inputs the store lists first.
const two = question("T4", ["team-q", "page-q"]);
const place = taskPlace(two, annotations);
same("place and title come from the same input", [place.kind, taskTitle(two, annotations)], [
  "file",
  "我们这个team和swarm在代码上没有任何复用么",
]);

// A name the person gave a task is its title; without one, its own words.
same("a renamed task goes by its name", taskTitle({ ...two, title: "Shared code" }, annotations), "Shared code");
same("an empty name does not hide its words", taskTitle({ ...two, title: "" }, annotations), taskTitle(two, annotations));

// A follow-up asked in a thread: its answer needs you until the thread is
// resolved, and resolving marks only the thread's first question.
const followUp = (rootStatus: string) => [
  note("root", "question", rootStatus, onTeam),
  note("root-a", "answer", "open", onTeam, "root"),
  note("again", "question", "answered", onTeam, "root-a"),
  note("again-a", "answer", "open", onTeam, "again"),
];
const asked = question("T5", ["again"]);
same("a follow-up's answer needs you", taskNeed(asked, followUp("answered")), "needs");
same("a follow-up in a resolved thread does not", taskNeed(asked, followUp("resolved")), "done");
same("and its thread is gone from Files", fileThreadRoots(followUp("resolved"), onTeam.path), []);

// One card done three times: a row of its own only once one was picked.
const files = (...paths: string[]) => ({ files: paths.map((path) => ({ path, added: 1, deleted: 0 })) });
const version = (n: number, more: Partial<Task>): Task => ({
  ...question(`V${n}`, [`v${n}`], "needs_review"),
  kind: "change",
  take: { card: "C", n, of: 3 },
  diff: files("a.py"),
  checks: { status: "passed" },
  ...more,
});
const wants = [1, 2, 3].map((n) => note(`v${n}`, "request", n === 3 ? "answered" : "needs_review", {}, "", "Fix add"));
const good = version(1, {});
const beyond = version(2, { limits: { only: ["a.py"], outside: ["b.py"] } });
const broken = version(3, { status: "failed", error: "usage limit reached", diff: undefined });
const lone = question("T7", ["page-q"]);
const three = [good, beyond, broken];
const ids = (tasks: Task[]) => lanesOf(tasks).map((l) => [l.task.id, l.versions.length]);

same("versions are one row", ids([lone, ...three]), [["T7", 0], ["V1", 3]]);
same("in the sidebar too", recentThreads({ tasks: [...three].reverse(), annotations: wants }).map((t) => [t.id, t.need, t.versions]), [
  ["V1", "needs", { card: "C", ids: ["V1", "V2", "V3"], ended: 3 }],
]);
same("and they wait for the person once", needing({ tasks: three, annotations: wants }), 1);
same("how each came out", three.map((t) => outcomeOf(t, wants)), ["passed", "failed", "error"]);
same("how they stand", tally(three, wants), "1 of 3 passed");
same("while one works", tally([good, beyond, version(3, { status: "queued" })], wants), "2 of 3 done");
same("when none passed", tally([beyond, broken], wants), "None of 2 passed");
const unsure = version(1, { checks: { status: "none" } });
same("one put away makes no new task", takesMessages({ ...three[0], worktree: "", take: { picked: false } }, wants), true);
same("one stopped part way did not pass", outcomeOf({ ...three[0], error: "stopped" }, wants), "error");
same("its time is that of its turns", [125, 59.7, 1.4, 0.2, 0].map((worked) => tookOf({ worked })), ["2 min", "1 min", "1 s", "1 s", ""]);
same("nothing run on it is no failure", outcomeOf(unsure, wants), "unsure");
same("and is said apart", tally([unsure, beyond, broken], wants), "1 of 3 not verified");
// One handed to another agent goes on without a session, as the service says.
const sentBack = { worktree: "/w/v1", session: "S" };
same("which can be sent back", [sentBack, { worktree: "/w/v1", session: "", away: {}, heard_to: -1 }, { worktree: "/w/v1", heard_to: 0 }, { ...sentBack, diff: { accepted: ["1"] } }, { ...sentBack, diff: { accepted: [] } }, { ...sentBack, status: "running" as const }].map((more) => goesOn(version(1, more), wants)), [
  true, false, true, false, true, false,
]);
same("nor does one stopped early need a session then", goesOn(version(1, { status: "failed", error: "stopped by you", diff: undefined, session: "", heard_to: 0 }), wants), true);
same("words are an answer", outcomeOf(version(3, { status: "done", diff: undefined, checks: undefined }), wants), "answer");

// Answers of one card, and the thread that reads them against each other.
const said = [1, 2].map((n) => version(n, { status: "done", diff: undefined, checks: undefined }));
const reads = (more: Partial<Task>): Task => ({ ...question("X1", ["x"], "done"), kind: "change", compares: { card: "C", versions: ["V1", "V2"] }, ...more });
const heard = (status: string) => [...[1, 2].map((n) => note(`v${n}`, "request", status, {}, "", "Why?")), note("x", "request", status)];
const needOf = (tasks: Task[], status = "resolved") => lanesOf(tasks).map((l) => [l.task.id, l.compare?.id, laneNeed(l, heard(status))]);
same("a comparison is part of its card", needOf([...said, reads({ status: "running" })]), [["V1", "X1", "working"]]);
same("its answer waits for the person", needOf([...said, reads({})], "answered"), [["V1", "X1", "needs"]]);
same("one that failed does not", needOf([...said, reads({ status: "failed" })]), [["V1", "X1", "done"]]);
same("nor does a version that failed, once the others were read", needOf([...said, version(3, { status: "failed", diff: undefined })]).map((l) => l[2]), ["done"]);
same("put away, they take it along", recentThreads({ tasks: [...said.map((t) => ({ ...t, status: "rejected" as const })), reads({})], annotations: heard("answered") }), []);
same("without its card it is a thread", ids([reads({})]), [["X1", 0]]);
same("the page of answers asks for no pick", [pageName(said, heard("answered")), pageName(three, wants)], ["2 answers", "Pick a version"]);

const merged = version(1, { status: "done", take: { card: "C", n: 1, of: 3, picked: true } });
const put = (t: Task) => ({ ...t, status: "rejected" as const, take: { ...t.take, picked: false, was: t.status } });
same("the one picked is the row", ids([merged, put(beyond), put(broken)]), [["V1", 0]]);
same("one brought back has its own", ids([merged, beyond, put(broken)]), [["V1", 0], ["V2", 0]]);
same("none picked is still found", ids(three.map(put)), [["V1", 0]]);
same("but is over", recentThreads({ tasks: three.map(put), annotations: wants }), []);
same("a fork stands under its version's row", recentThreads({ tasks: [...three, { ...lone, parent: "V2" }], annotations: wants }).at(-1)?.parent, "V1");
same(
  "tests it changed",
  testsChanged({ diff: files("src/a.py", "test/x.py", "test_a.py", "a.test.ts", "pkg/a_test.go", "contest.py", "latest/x.py", "FooTest.java") }),
  ["test/x.py", "test_a.py", "a.test.ts", "pkg/a_test.go", "FooTest.java"],
);
same("modes that ask nothing", ["", "auto", "bypassPermissions", "manual", "acceptEdits", "plan"].filter(worksAlone), ["", "auto", "bypassPermissions"]);

if (failures) {
  console.error(`${failures} check(s) failed`);
  process.exit(1);
}
console.log("inbox rows agree with their threads");
