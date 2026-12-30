// Check that comments on a change's lines are read from the notes, with each
// answer on its own line, and that none is lost or sent twice on the way.
//
//   node --experimental-strip-types tools/comments-check.mts
import {
  agentHas,
  commentsMessage,
  commentsOf,
  dropKept,
  keepComment,
  numbered,
  placeComments,
  saveComment,
  toSend,
  type Kept,
} from "../src/lib/lineComments.ts";
import type { Annotation } from "../src/lib/model.ts";

let failures = 0;
function same(label: string, got: unknown, want: unknown) {
  if (JSON.stringify(got) === JSON.stringify(want)) return;
  failures++;
  console.error(`✗ ${label}\n    got  ${JSON.stringify(got)}\n    want ${JSON.stringify(want)}`);
}

const store = new Map<string, string>();
Object.assign(globalThis, {
  localStorage: {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
  },
});
const here = (task: string): Kept[] => JSON.parse(store.get(`codenib.lines:${task}`) ?? "[]");

const TASK = "T1";
const note = (id: string, over: Partial<Annotation> = {}): Annotation => ({
  id,
  kind: "comment",
  text: `about ${id}`,
  author: "human",
  status: "draft",
  on: { path: "a.py", side: "new", start_line: 12, quote: "  x = 1" },
  reply_to: "",
  task: TASK,
  created: "2026-12-27T10:00:00Z",
  updated: "2026-12-27T10:00:00Z",
  ...over,
});
const answer = (to: string, text: string) => note(`r-${to}`, { kind: "answer", author: "agent", status: "open", reply_to: to, text });
const none = new Set<string>();
const states = (notes: Annotation[], going = none, kept: Kept[] = [], working = false) =>
  commentsOf(TASK, notes, kept, going, working).map((c) => [c.id, c.state, c.answer ?? ""]);

// An added line and a removed one, commented and answered together.
const removed = { path: "a.py", side: "old" as const, quote: "  x = 0" };
same(
  "each answer is on the line it is about",
  states([note("A", { status: "answered" }), note("B", { status: "answered", on: removed }), answer("A", "One."), answer("B", "Two.")]),
  [["A", "answered", "One."], ["B", "answered", "Two."]],
);
same("one the agent did not set apart has none", states([note("A", { status: "answered" })]), [["A", "answered", ""]]);
same("another change's comments stay with it", states([note("A", { task: "T2" }), note("Q", { kind: "question" })]), []);
same("one put away is gone", states([note("A", { status: "resolved" })]), []);
same("one the agent did not get to is to be sent again", commentsOf(TASK, [note("A", { status: "failed" })], [], none, false).map(toSend), [true]);
same("one on its way is not to be sent", states([note("A"), note("B")], new Set(["A"])), [["A", "sent", ""], ["B", "draft", ""]]);
agentHas(["H"]);
same("nor one the agent has, before the notes say so", states([note("H")]), [["H", "sent", ""]]);
same("which they then do", states([note("H", { status: "failed" })]), [["H", "failed", ""]]);

// The lines they stand under.
const rows = numbered("@@ -10,3 +11,3 @@", [" a", "-  x = 0", "+  x = 1", "+  x = 1"]).map((l, i) => ({ key: `h:${i}`, n: l.n, sign: l.sign, line: l.text }));
const placed = placeComments(commentsOf(TASK, [note("A"), note("B", { on: removed }), note("C", { on: { ...removed, quote: "gone" } })], [], none, false), rows);
same("a comment stands under its line, removed or not", [...placed], [["A", "h:2"], ["B", "h:1"]]);
same("the message quotes both", commentsMessage(commentsOf(TASK, [note("A"), note("B", { on: removed })], [], none, false)), "> a.py:12  x = 1\nabout A\n\n> a.py (removed)  x = 0\nabout B");

// Written here, then saved: once, and never shown twice or not at all.
const calls: [string, string, unknown][] = [];
let refuse = "";
const call = async <T,>(_: string, method: string, path: string, body?: unknown): Promise<T> => {
  calls.push([method, path, body]);
  if (refuse) throw new Error(refuse);
  return { id: `N${calls.length}` } as T;
};
const line = { path: "a.py", n: "", sign: "-", line: "  x = 0" };
const made = keepComment(TASK, line, "Keep it");
same("it shows at once", states([], none, here(TASK)), [[made.id, "draft", ""]]);
const [one, two] = await Promise.all([saveComment(call, "r", "/notes", TASK, made.id), saveComment(call, "r", "/notes", TASK, made.id)]);
same("it is saved once", [one, two, await saveComment(call, "r", "/notes", TASK, made.id), calls.length], ["N1", "N1", "N1", 1]);
same("with the side its line is on", calls[0][2], { kind: "comment", text: "Keep it", task: TASK, on: { path: "a.py", side: "old", quote: "  x = 0" } });
same("it shows until the notes have it", states([], none, here(TASK)), [["N1", "draft", ""]]);
same("and once after", states([note("N1")], none, here(TASK)), [["N1", "draft", ""]]);
dropKept(TASK, ["N1"]);
same("then nothing is kept here", here(TASK), []);

// A service that does not answer: the words stay, and are tried again.
refuse = "HTTP 502";
const lost = keepComment(TASK, { ...line, n: "12", sign: "+" }, "Why?");
await saveComment(call, "r", "/notes", TASK, lost.id).catch(() => undefined);
same("words not saved are not lost", here(TASK).map((c) => c.words), ["Why?"]);
refuse = "";
same("a second try saves them", await saveComment(call, "r", "/notes", TASK, lost.id), `N${calls.length}`);
dropKept(TASK, [lost.id]);

// Deleted while it was being saved.
const gone = keepComment(TASK, line, "Never mind");
const late = saveComment(call, "r", "/notes", TASK, gone.id);
dropKept(TASK, [gone.id]);
const id = await late;
same("one deleted meanwhile is not left among the notes", calls[calls.length - 1].slice(0, 2), ["DELETE", `/notes/${id}`]);

// An older CodeNib keeps no comments: they are answered in the conversation.
const old: Kept = { id: "L", path: "a.py", n: "12", sign: "+", line: "x", words: "Why?", sent: true };
same("one an older service has is sent, then answered", [states([], none, [old], true), states([], none, [old])], [[["L", "sent", ""]], [["L", "answered", ""]]]);

if (failures) {
  console.error(`${failures} failed`);
  process.exit(1);
}
console.log("Comments on a change are kept, sent once and answered on their lines");
