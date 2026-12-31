// Check that bold words read as bold in Chinese and Japanese, where no space
// stands between them and what follows, and that other Markdown is as it was.
//
//   node --experimental-strip-types tools/markdown-check.mts
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ReactMarkdown from "react-markdown";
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

if (failures) {
  console.error(`${failures} failed`);
  process.exit(1);
}
console.log("Bold reads as bold in Chinese and Japanese, and other Markdown is as it was");
