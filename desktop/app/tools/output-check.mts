// Check that what a command printed is read for the shape it has, and never
// for one it has not.
//
//   node --experimental-strip-types tools/output-check.mts
import { endsOf, shapeOf } from "../src/lib/output.ts";

const problems: string[] = [];
const check = (name: string, ok: boolean) => void (ok || problems.push(name));

const table = shapeOf('[{"kernel":"blur","ns":0.088,"ok":true},{"kernel":"copy","ns":0.072}]\n');
check("rows of the same fields are a table", table.kind === "table" && table.columns.join() === "kernel,ns,ok" && table.rows[1].join("|") === "copy|0.072|");

check("only a column of numbers ends at one edge", table.kind === "table" && table.numbers.join() === "false,true,false");

const fields = shapeOf('{"chip":"Apple M6","runs":7,"sizes":[64,128]}');
check("one object is a list of fields", fields.kind === "fields" && fields.pairs[2][1] === "64, 128");

for (const [name, text] of [
  ["text that starts like JSON", "[INFO] started\n[INFO] done"],
  ["an object holding objects", '{"a":{"b":1},"c":2}'],
  ["a list of numbers", "[1,2,3]"],
  ["one row", '[{"a":1}]'],
  ["plain text", "4 passed in 0.02s"],
] as const)
  check(`${name} stays text`, shapeOf(text).kind === "text");

const long = Array.from({ length: 100 }, (_, i) => `line ${i}`);
const ends = endsOf(long);
check("long text keeps its two ends", !!ends && ends.head[0] === "line 0" && ends.tail[11] === "line 99" && ends.between === 76);
check("short text is whole", endsOf(long.slice(0, 40)) === null);

if (problems.length) {
  console.error(problems.join("\n"));
  process.exit(1);
}
console.log("output checks passed");
