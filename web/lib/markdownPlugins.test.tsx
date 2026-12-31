// SPDX-FileCopyrightText: 2026 CodeNib Contributors
//
// SPDX-License-Identifier: Apache-2.0

import { renderToStaticMarkup } from "react-dom/server";
import ReactMarkdown from "react-markdown";
import { describe, expect, it } from "vitest";
import { MARKDOWN } from "./markdownPlugins";

const html = (text: string) =>
  renderToStaticMarkup(<ReactMarkdown remarkPlugins={MARKDOWN}>{text}</ReactMarkdown>);

describe("bold where no space follows it", () => {
  it.each([
    ["**检查完成。**接着执行下一步。", "<p><strong>检查完成。</strong>接着执行下一步。</p>"],
    ["前文**“重点”**后文", "<p>前文<strong>“重点”</strong>后文</p>"],
    ["把**`fft_size`**改成 1024", "<p>把<strong><code>fft_size</code></strong>改成 1024</p>"],
    ["**確認しました。**次へ進みます", "<p><strong>確認しました。</strong>次へ進みます</p>"],
  ])("reads %s", (text, want) => expect(html(text)).toBe(want));

  it("leaves other Markdown as it was", () => {
    expect(html("a**b**c and 2**3")).toBe("<p>a<strong>b</strong>c and 2**3</p>");
    expect(html("snake_case_name and ~~old~~")).toBe("<p>snake_case_name and <del>old</del></p>");
  });
});
