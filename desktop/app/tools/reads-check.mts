// Check which reads share one request: the same read asked twice at once goes
// out once, but none joins a read from before a change, or from before a
// thread ended, whose answer may be of the thread at work.
//
//   node --experimental-strip-types tools/reads-check.mts
import { backend } from "../src/lib/backend.ts";

let failures = 0;
function same(label: string, got: unknown, want: unknown) {
  if (JSON.stringify(got) === JSON.stringify(want)) return;
  failures++;
  console.error(`✗ ${label}\n    got  ${JSON.stringify(got)}\n    want ${JSON.stringify(want)}`);
}

// Each request waits here until it is answered.
const sent: { repo: string; answer: (with_: string) => void }[] = [];
const invoke = (_: string, { repo }: { repo: string }) => new Promise<string>((answer) => sent.push({ repo, answer }));
Object.assign(globalThis, { window: { __TAURI__: { core: { invoke } } } });
const diff = (repo: string) => backend.api<string>(repo, "GET", "/api/repos/x/tasks/1/diff");

// While the thread works, two that ask at once share one request.
const polled = [diff("shop"), diff("shop")];
same("the same read twice", sent.length, 1);

// It ends: what is asked now goes out by itself, in this project only.
const elsewhere = diff("bank");
backend.threadsMoved("shop");
const last = diff("shop");
same("a read after the end", sent.map((s) => s.repo), ["shop", "bank", "shop"]);
void diff("bank");
same("a read of another project", sent.length, 3);

// The first answer comes last, and only to those who asked before the end.
sent[2].answer("nothing changed");
same("the last read", await last, "nothing changed");
sent[0].answer("half of it is gone");
same("the reads before it", await Promise.all(polled), ["half of it is gone", "half of it is gone"]);
sent[1].answer("");
await elsewhere;

// Answered reads are not kept.
void diff("shop");
same("a read once all are answered", sent.length, 4);

if (failures) process.exit(1);
console.log("reads are shared as they should be");
