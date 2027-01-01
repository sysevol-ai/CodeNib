// Check which version the chart of a kernel's versions draws as the best: one
// with a real gain on the best before it, and none whose answer is wrong. And
// what is said of a record that a measuring service holds.
//
//   node --experimental-strip-types tools/trials-check.mts
import { atOtherSizes, baselineOf, calledOf, descent, measuredBy, trialsOf, versionNamed, type Result, type Trials } from "../src/lib/trials.ts";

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

// What a measuring service holds of a search (codenib/tune/record.py): names
// of its own, a baseline that is not the code before, and a version it could
// not time.
const gpu = { id: "cuda", name: "H100", before: 2, baseline: "the reference", machine: "gpu-box", how: "In turns beside the reference", also: [{ at: "n 1,023" }] };
const one = { title: "One pass", why: "", diff: "", path: "k.cu" };
const held = {
  chips: [gpu],
  source: { service: "measure", search: "s-1" },
  total: 9,
  versions: [
    { ...one, id: "p_3f9a2c41d07be5a1c2d3", on: { cuda: { state: "timed", verdict: "faster", saved: 0.25, at: [{ at: "n 1,023", verdict: "slower", saved: -0.1 }] } } },
    { ...one, id: "p_77b0", parent: "p_3f9a2c41d07be5a1c2d3", on: { cuda: { state: "failed", stage: "build" } } },
  ],
} as Trials;
const mine = { chips: [chip], versions: [] } as Trials;

same("a service's versions are called by their place", ["p_3f9a2c41d07be5a1c2d3", "p_77b0", "gone"].map((id) => calledOf(held, id)), ["1", "2", "gone"]);
same("and CodeNib's own by their number", calledOf(mine, "7"), "7");
same("what a version is timed beside", [baselineOf(gpu), baselineOf(chip)], ["the reference", "the code before"]);
same("who measured, and how many are shown", measuredBy(held, gpu), ["Measured by measure on gpu-box, not by CodeNib. 2 of its 9 versions are shown.", "In turns beside the reference."]);
same("nobody else measured what CodeNib did", measuredBy(mine, chip), []);
same(
  "one that could not be timed takes no lead",
  descent(held, gpu).map((s) => [s.title, s.state, s.led, s.best]),
  [["The reference", "timed", false, 2], ["One pass", "timed", true, 1.5], ["One pass", "failed", false, 1.5]],
);
same("slower at another size, where no turns are counted", atOtherSizes(gpu, held.versions[0].on.cuda), ["At n 1,023 it takes 10% more time than the reference.", "", ""]);
same(
  "a version in a sentence, also one a long search no longer sends",
  ["p_77b0", "p_gone"].map((id) => versionNamed(held, id)),
  ["version 2", "a version that is not shown here"],
);
same("and CodeNib's own by its number", versionNamed(mine, "3"), "version 3");

// A search in its first minutes: nothing has a time, and it is shown as that.
const begun = { ...held, chips: [{ id: "cuda", name: "H100 PCIe", baseline: "the reference" }], versions: [{ ...one, id: "p_1", on: { cuda: { state: "measuring" } } }] } as Trials;
same("a search is shown before anything is timed", trialsOf({ trials: begun }) === begun, true);
same("with no step to draw", descent(begun, begun.chips[0]), []);
same("what CodeNib has not begun to measure is not shown", trialsOf({ trials: { chips: [{ id: "cpu", name: "CPU" }], versions: [] } as Trials }), null);

if (failures) process.exit(1);
console.log("the best version: all as expected");
