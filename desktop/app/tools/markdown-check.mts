// Check that bold words read as bold in Chinese and Japanese, where no space
// stands between them and what follows, and that other Markdown is as it was;
// and that a document's own lines, as a change to one shows them, are coloured
// as Markdown and never as code.
//
//   node --experimental-strip-types tools/markdown-check.mts
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ReactMarkdown from "react-markdown";
import { highlightLines, languageFor } from "../src/lib/highlight.ts";
import { MARKDOWN } from "../src/lib/markdownPlugins.ts";

let failures = 0;
function reads(text: string, want: string) {
  const got = renderToStaticMarkup(createElement(ReactMarkdown, { remarkPlugins: MARKDOWN }, text));
  if (got === `<p>${want}</p>`) return;
  failures++;
  console.error(`✗ ${text}\n    got  ${got}\n    want <p>${want}</p>`);
}

reads("**检查完成。**接着执行下一步。", "<strong>检查完成。</strong>接着执行下一步。");
reads("前文**“重点”**后文", "前文<strong>“重点”</strong>后文");
reads("把**`fft_size`**改成 1024", "把<strong><code>fft_size</code></strong>改成 1024");
reads("**確認しました。**次へ進みます", "<strong>確認しました。</strong>次へ進みます");
reads("这是**重点**。", "这是<strong>重点</strong>。");
reads("a**b**c and 2**3", "a<strong>b</strong>c and 2**3");
reads("plain **bold.** then", "plain <strong>bold.</strong> then");
reads("snake_case_name and ~~old~~", "snake_case_name and <del>old</del>");

// A line of a change is coloured alone, so it has to say by itself what it is.
function shows(line: string, file: string, want: string) {
  const got = highlightLines(line, file)[0];
  if (got === want) return;
  failures++;
  console.error(`✗ a line of ${file}: ${line}\n    got  ${got}\n    want ${want}`);
}

const words = "adds the prices up and rounds once, at the end.";
shows(words, "docs/orders.md", words);
shows(words, "notes/orders.txt", words);
shows(`\`total\` ${words}`, "docs/orders.md", `<span class="hljs-code">\`total\`</span> ${words}`);
shows("# Orders", "docs/orders.md", '<span class="hljs-section"># Orders</span>');
shows("return sum(prices)", "shop/pricing.py", '<span class="hljs-keyword">return</span> <span class="hljs-built_in">sum</span>(prices)');
for (const [file, want] of [
  ["AGENTS.md", "markdown"],
  ["docs.v2/Makefile", "makefile"],
  ["docker/Dockerfile", "dockerfile"],
  ["src/flash_attn.cu", "cuda"],
  ["LICENSE", ""],
]) {
  const got = languageFor(file);
  if (got === want) continue;
  failures++;
  console.error(`✗ ${file} is ${got || "no language"}, want ${want || "no language"}`);
}

if (failures) {
  console.error(`${failures} failed`);
  process.exit(1);
}
console.log("Bold reads as bold in Chinese and Japanese, other Markdown is as it was, and a document's lines are not coloured as code");
