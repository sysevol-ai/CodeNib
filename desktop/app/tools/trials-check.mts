// Check which version the chart of a kernel's versions draws as the best: one
// with a real gain on the best before it, and none whose answer is wrong.
//
//   node --experimental-strip-types tools/trials-check.mts
import { descent, type Result, type Trials } from "../src/lib/trials.ts";

let failures = 0;
function same(label: string, got: unknown, want: unknown) {
  if (JSON.stringify(got) === JSON.stringify(want)) return;
  failures++;
  console.error(`✗ ${label}\n    got  ${JSON.stringify(got)}\n    want ${JSON.stringify(want)}`);
}

const chip = { id: "cpu", name: "CPU", before: 10 };
const faster = (saved: number, over?: Result["over"]): Result => ({ state: "timed", verdict: "faster", saved, ...(over && { over }) });
const steps = (...on: Result[]) => {
  const versions = on.map((r, i) => ({ id: String(i + 1), title: "", why: "", diff: "", path: "", on: { cpu: r } }));
  return descent({ chips: [chip], versions } as Trials, chip).map((s) => [s.led, s.best]);
};
const notOver2 = { id: "2", verdict: "same", saved: 0, won: [6, 12] } as const;

same("no gain on the best before it", steps(faster(0.2), faster(0.5, { ...notOver2, id: "1", verdict: "faster" }), faster(0.5, notOver2)), [[false, 10], [true, 8], [true, 5], [false, 5]]);
same("the best was wrong", steps(faster(0.2), { state: "wrong" }, faster(0.4, notOver2)), [[false, 10], [true, 8], [false, 8], [true, 6]]);
same("and what beat only that", steps(faster(0.2), { state: "wrong" }, faster(0.1, notOver2)), [[false, 10], [true, 8], [false, 8], [false, 8]]);

if (failures) process.exit(1);
console.log("the best version: all as expected");
