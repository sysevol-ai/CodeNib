// Check that bold words read as bold in Chinese and Japanese, where no space
// stands between them and what follows, and that other Markdown is as it was;
// and that a document's own lines, as a change to one shows them, are coloured
// as Markdown and never as code; and that GitHub's alerts are told in words,
// and a document's title before what the document says about itself.
//
//   node --experimental-strip-types tools/markdown-check.mts
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ReactMarkdown from "react-markdown";
import { highlightLines, languageFor } from "../src/lib/highlight.ts";
import { MARKDOWN, titleFirst } from "../src/lib/markdownPlugins.ts";

let failures = 0;
function draws(text: string, want: string) {
  const got = renderToStaticMarkup(createElement(ReactMarkdown, { remarkPlugins: MARKDOWN }, text)).replace(/\n/g, "");
  if (got === want) return;
  failures++;
  console.error(`✗ ${text}\n    got  ${got}\n    want ${want}`);
}
const reads = (text: string, want: string) => draws(text, `<p>${want}</p>`);

reads("**检查完成。**接着执行下一步。", "<strong>检查完成。</strong>接着执行下一步。");
reads("前文**“重点”**后文", "前文<strong>“重点”</strong>后文");
reads("把**`fft_size`**改成 1024", "把<strong><code>fft_size</code></strong>改成 1024");
reads("**確認しました。**次へ進みます", "<strong>確認しました。</strong>次へ進みます");
reads("这是**重点**。", "这是<strong>重点</strong>。");
reads("a**b**c and 2**3", "a<strong>b</strong>c and 2**3");
reads("plain **bold.** then", "plain <strong>bold.</strong> then");
reads("snake_case_name and ~~old~~", "snake_case_name and <del>old</del>");

// GitHub's alerts say in a word what they are, and other quotations stay as
// they are written.
const alert = (name: string, words: string) => `<blockquote><p class="md-alert">${name}</p>${words}</blockquote>`;
draws("> [!NOTE]\n> Codes are read in any case.", alert("Note", "<p>Codes are read in any case.</p>"));
draws("> [!warning]\n>\n> `SPRING` ends in May.", alert("Warning", "<p><code>SPRING</code> ends in May.</p>"));
draws("> [!TIP]\n> **Round** once.", alert("Tip", "<p><strong>Round</strong> once.</p>"));
draws("> [!NOTE] in a sentence", "<blockquote><p>[!NOTE] in a sentence</p></blockquote>");
draws("> Round once.", "<blockquote><p>Round once.</p></blockquote>");

function begins(text: string, want: string) {
  const got = titleFirst(text);
  if (got === want) return;
  failures++;
  console.error(`✗ ${JSON.stringify(text)}\n    got  ${JSON.stringify(got)}\n    want ${JSON.stringify(want)}`);
}

const own = "````yaml front-matter\nowner: till\n# not a title\n````";
begins(`${own}\n\n# Orders\n\nAn order.`, `# Orders\n\n${own}\n\nAn order.`);
begins(`${own}\n\n# Orders`, `# Orders\n\n${own}`);
begins(`${own}\n\nAn order.\n\n# Later`, `${own}\n\nAn order.\n\n# Later`);
begins("# Orders\n\nAn order.", "# Orders\n\nAn order.");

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
console.log("Bold reads as bold in Chinese and Japanese, other Markdown is as it was, a document begins with its title, and its lines are not coloured as code");
