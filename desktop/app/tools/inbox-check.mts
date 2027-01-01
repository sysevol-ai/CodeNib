// Check that an Inbox row's status, the place it names and the place a click
// opens all come from the same question.
//
//   node --experimental-strip-types tools/inbox-check.mts
import {
  fileThreadRoots,
  taskNeed,
  taskPlace,
  taskTitle,
  type Anchor,
  type Annotation,
  type Task,
} from "../src/lib/model.ts";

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

if (failures) {
  console.error(`${failures} check(s) failed`);
  process.exit(1);
}
console.log("inbox rows agree with their threads");
