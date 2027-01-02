// Syntax colour for code in the window, with highlight.js. A whole snippet is
// highlighted at once, so a string or comment that spans lines keeps its
// colour, then split into lines for the numbered rows.

import type { LanguageFn } from "highlight.js";
import hljs from "highlight.js/lib/core";
import bash from "highlight.js/lib/languages/bash";
import c from "highlight.js/lib/languages/c";
import cpp from "highlight.js/lib/languages/cpp";
import csharp from "highlight.js/lib/languages/csharp";
import css from "highlight.js/lib/languages/css";
import diff from "highlight.js/lib/languages/diff";
import dockerfile from "highlight.js/lib/languages/dockerfile";
import go from "highlight.js/lib/languages/go";
import ini from "highlight.js/lib/languages/ini";
import java from "highlight.js/lib/languages/java";
import javascript from "highlight.js/lib/languages/javascript";
import json from "highlight.js/lib/languages/json";
import kotlin from "highlight.js/lib/languages/kotlin";
import makefile from "highlight.js/lib/languages/makefile";
import markdown from "highlight.js/lib/languages/markdown";
import php from "highlight.js/lib/languages/php";
import plaintext from "highlight.js/lib/languages/plaintext";
import python from "highlight.js/lib/languages/python";
import ruby from "highlight.js/lib/languages/ruby";
import rust from "highlight.js/lib/languages/rust";
import sql from "highlight.js/lib/languages/sql";
import swift from "highlight.js/lib/languages/swift";
import typescript from "highlight.js/lib/languages/typescript";
import xml from "highlight.js/lib/languages/xml";
import yaml from "highlight.js/lib/languages/yaml";

/** C++ and the words a chip's own dialect adds to it. */
const dialect =
  (...words: string[]): LanguageFn =>
  (api) => {
    const grammar = cpp(api);
    (grammar.keywords as { keyword: string[] }).keyword.push(...words);
    return grammar;
  };
// Words such as `kernel` and `device` are names in C++, so it is not given them.
const cuda = dialect("__global__", "__device__", "__host__", "__shared__", "__constant__", "__managed__", "__restrict__", "__forceinline__", "__noinline__");
const metal = dialect("kernel", "vertex", "fragment", "device", "constant", "threadgroup", "thread", "threadgroup_imageblock", "texture2d", "sampler");
const opencl = dialect("__kernel", "__global", "__local", "__constant", "__private", "kernel", "global", "local", "constant", "private");

/** Words for a reader. What is known to be prose is never coloured as code. */
const prose = { markdown, plaintext };

const languages = {
  ...prose,
  bash,
  c,
  cpp,
  cuda,
  metal,
  opencl,
  csharp,
  css,
  diff,
  dockerfile,
  go,
  ini,
  java,
  javascript,
  json,
  kotlin,
  makefile,
  php,
  python,
  ruby,
  rust,
  sql,
  swift,
  typescript,
  xml,
  yaml,
};
for (const [name, grammar] of Object.entries(languages)) hljs.registerLanguage(name, grammar);
/** What a block that does not name its language is guessed to be. */
const guessed = Object.keys(languages).filter((name) => !(name in prose));

const aliases: Record<string, keyof typeof languages> = {
  "c#": "csharp",
  cc: "cpp",
  cu: "cuda",
  cuh: "cuda",
  hip: "cpp",
  cl: "opencl",
  cs: "csharp",
  cxx: "cpp",
  docker: "dockerfile",
  h: "cpp",
  hh: "cpp",
  hpp: "cpp",
  hxx: "cpp",
  htm: "xml",
  html: "xml",
  js: "javascript",
  jsx: "javascript",
  make: "makefile",
  md: "markdown",
  mdx: "markdown",
  mjs: "javascript",
  patch: "diff",
  console: "bash",
  py: "python",
  pycon: "python",
  pyx: "python",
  pyi: "python",
  rb: "ruby",
  rs: "rust",
  rst: "plaintext",
  scss: "css",
  sh: "bash",
  shell: "bash",
  svg: "xml",
  text: "plaintext",
  toml: "ini",
  zsh: "bash",
  ts: "typescript",
  tsx: "typescript",
  txt: "plaintext",
  yml: "yaml",
};

/** A highlight.js language for a file name or a fence's info string. */
export function languageFor(nameOrFence?: string | null): string {
  const raw = (nameOrFence ?? "").trim().toLowerCase().split(/\s+/)[0] ?? "";
  const name = raw.split("/").pop() ?? "";
  const key = name.includes(".") ? (name.split(".").pop() ?? "") : name;
  return aliases[key] ?? (key in languages ? key : "");
}

function escapeHtml(text: string): string {
  return text.replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[ch]!);
}

const SHELL = /("(?:[^"\\]|\\.)*"?|'[^']*'?)|(#[^\n]*)|(\|\|?|&&?|;|\n|\$?\(|\)|\d*[<>]+&?\d*)|(\s+)|([^\s"'|&;()<>]+)/g;

/** A command line as HTML: the programs it runs, its strings and comments. A
 *  shell grammar colours `log` in `git log` or `test` in `npm test` as if
 *  they were shell words of their own; here only what is run is coloured. */
export function highlightCommand(text: string): string {
  const paint = (kind: string, words: string) => `<span class="hljs-${kind}">${escapeHtml(words)}</span>`;
  let runs = true; // the next word is a program
  let glued = false; // the last token was a word or a string
  return [...text.matchAll(SHELL)]
    .map(([all, string, comment, operator, space]) => {
      if (space !== undefined) {
        glued = false;
        return all;
      }
      if (operator !== undefined) {
        glued = false;
        if (!/[<>]/.test(operator)) runs = operator !== ")";
        return escapeHtml(all);
      }
      if (comment !== undefined && !glued) return paint("comment", all);
      const starts = !glued;
      glued = true;
      if (string !== undefined) {
        if (starts) runs = false;
        return paint("string", all);
      }
      if (!runs || !starts || /^\w+=/.test(all)) return escapeHtml(all);
      runs = false;
      return paint("built_in", all);
    })
    .join("");
}

/** Split highlighted HTML into lines, closing and reopening the spans that
 *  are open at each line break so every line is well formed on its own. */
export function splitHighlighted(html: string): string[] {
  const lines: string[] = [];
  const open: string[] = [];
  let line = "";
  const re = /<span[^>]*>|<\/span>|\n|[^<\n]+|</g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(html))) {
    const token = m[0];
    if (token === "\n") {
      lines.push(line + "</span>".repeat(open.length));
      line = open.join("");
    } else if (token.startsWith("<span")) {
      open.push(token);
      line += token;
    } else if (token === "</span>") {
      open.pop();
      line += token;
    } else {
      line += token;
    }
  }
  lines.push(line + "</span>".repeat(open.length));
  return lines;
}

/** Each line of `code` as safe HTML, coloured when the language is known. */
export function highlightLines(code: string, language?: string): string[] {
  const lang = languageFor(language);
  let html: string;
  try {
    html = lang
      ? hljs.highlight(code, { language: lang, ignoreIllegals: true }).value
      : hljs.highlightAuto(code, guessed).value;
  } catch {
    html = escapeHtml(code);
  }
  return splitHighlighted(html);
}
