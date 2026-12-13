import { LanguageSupport, StreamLanguage, type StringStream } from "@codemirror/language";

/** Small line-by-line modes for files the editor has no full grammar for,
 *  so they keep the read view's colours while they are edited: TOML and INI
 *  (pyproject.toml, setup.cfg), shell scripts and Makefiles. Token names are
 *  highlight tags (``string``, ``propertyName``…), coloured by the editor's
 *  own style. */

type Quote = { quote: string | null };

/** A quoted string from its opening quote; true when it ends on this line. */
function quoted(stream: StringStream, quote: string): boolean {
  let escaped = false;
  let ch: string | void;
  while ((ch = stream.next()) != null) {
    if (ch === quote && !escaped) return true;
    escaped = !escaped && ch === "\\" && quote !== "'";
  }
  return false;
}

/** TOML and INI: ``[section]`` headers, ``key =`` names, strings (also
 *  triple-quoted, over lines), numbers, dates, booleans and comments. */
const tomlParser = {
  name: "toml",
  startState: (): Quote & { value: boolean } => ({ quote: null, value: false }),
  token(stream: StringStream, state: Quote & { value: boolean }): string | null {
    if (stream.sol()) state.value = false;
    if (state.quote) {
      // Inside a triple-quoted string that began on an earlier line.
      while (!stream.eol()) {
        if (stream.match(state.quote)) {
          state.quote = null;
          return "string";
        }
        stream.next();
      }
      return "string";
    }
    if (stream.eatSpace()) return null;
    if (stream.match(/^[#;]/)) {
      stream.skipToEnd();
      return "comment";
    }
    if (stream.sol() || !state.value) {
      if (stream.match(/^\[\[?[^\]]*\]\]?/)) return "heading";
    }
    if (stream.match('"""') || stream.match("'''")) {
      const quote = stream.current();
      while (!stream.eol()) {
        if (stream.match(quote)) return "string";
        stream.next();
      }
      state.quote = quote;
      return "string";
    }
    const ch = stream.peek();
    if (ch === '"' || ch === "'") {
      stream.next();
      quoted(stream, ch);
      return "string";
    }
    if (!state.value && stream.match(/^[A-Za-z0-9_.\-]+(?=\s*[=:])/)) return "propertyName";
    if (stream.match(/^[=:]/)) {
      state.value = true;
      return "operator";
    }
    if (stream.match(/^\d{4}-\d{2}-\d{2}([T ][\d:.]+(Z|[+-]\d{2}:\d{2})?)?/)) return "number";
    if (stream.match(/^[+-]?(0x[\da-fA-F_]+|0o[0-7_]+|0b[01_]+|(\d[\d_]*)(\.\d[\d_]*)?([eE][+-]?\d+)?|inf|nan)\b/)) return "number";
    if (stream.match(/^(true|false|yes|no|on|off)\b/i)) return "bool";
    // In an inline table ``{ a = 1, b = 2 }`` each key starts after { or ,
    // (a key needs a following = so array items are not taken for one).
    if (stream.match(/^[{,]/)) {
      state.value = false;
      return "punctuation";
    }
    if (stream.match(/^[[\]}]/)) return "punctuation";
    stream.next();
    return null;
  },
  languageData: { commentTokens: { line: "#" } },
};

const SHELL_WORDS =
  /^(if|then|else|elif|fi|for|while|until|do|done|case|esac|in|function|return|exit|local|export|readonly|set|unset|shift|source|eval|exec|trap|break|continue)\b/;

/** Shell: comments, strings, ``$names``, keywords and the command of a line. */
const shellParser = {
  name: "shell",
  startState: (): Quote & { command: boolean } => ({ quote: null, command: true }),
  token(stream: StringStream, state: Quote & { command: boolean }): string | null {
    if (stream.sol()) state.command = true;
    if (state.quote) {
      // A string that runs over lines.
      if (quoted(stream, state.quote)) state.quote = null;
      return "string";
    }
    if (stream.eatSpace()) return null;
    if (stream.match("#")) {
      stream.skipToEnd();
      return "comment";
    }
    const ch = stream.peek();
    if (ch === '"' || ch === "'") {
      stream.next();
      if (!quoted(stream, ch)) state.quote = ch;
      state.command = false;
      return "string";
    }
    if (stream.match(/^\$(\{[^}]*\}|\(|[A-Za-z_][\w]*|[0-9@*#?$!-])/)) return "variableName";
    if (stream.match(/^[|;&]+/)) {
      state.command = true;
      return "operator";
    }
    if (stream.match(SHELL_WORDS)) {
      state.command = true;
      return "keyword";
    }
    if (stream.match(/^[A-Za-z_][\w]*(?==)/)) return "propertyName";
    if (stream.match(/^-{1,2}[\w-]+/)) return "attributeName";
    if (stream.match(/^\d+\b/)) return "number";
    if (stream.match(/^[^\s|;&"'$#=()]+/)) {
      if (state.command) {
        state.command = false;
        return "variableName.function";
      }
      return null;
    }
    stream.next();
    return null;
  },
  languageData: { commentTokens: { line: "#" } },
};

/** Makefile: comments, targets, ``$(variables)``, ``NAME =`` and recipes as shell. */
const makeParser = {
  name: "makefile",
  startState: (): Quote & { command: boolean; recipe: boolean } => ({ quote: null, command: true, recipe: false }),
  token(stream: StringStream, state: Quote & { command: boolean; recipe: boolean }): string | null {
    if (stream.sol()) state.recipe = stream.peek() === "\t";
    if (state.recipe) return shellParser.token(stream, state);
    if (stream.eatSpace()) return null;
    if (stream.match("#")) {
      stream.skipToEnd();
      return "comment";
    }
    if (stream.match(/^\$[({][^)}]*[)}]/) || stream.match(/^\$./)) return "variableName";
    if (stream.sol() && stream.match(/^[A-Za-z_][\w.-]*(?=\s*[:+?]?=)/)) return "propertyName";
    if (stream.sol() && stream.match(/^[^:#=\s][^:#=]*(?=:(?!=))/)) return "variableName.function";
    if (stream.match(/^(ifeq|ifneq|ifdef|ifndef|else|endif|include|define|endef|export|override)\b/)) return "keyword";
    stream.next();
    return null;
  },
  languageData: { commentTokens: { line: "#" } },
};

let toml: LanguageSupport | null = null;
let shell: LanguageSupport | null = null;
let make: LanguageSupport | null = null;

/** The mode for a file the full grammars do not cover, or null. */
export function streamLanguageFor(file: string): LanguageSupport | null {
  const name = file.split("/").pop()?.toLowerCase() ?? "";
  const ext = name.includes(".") ? name.split(".").pop()! : "";
  if (["toml", "ini", "cfg", "conf", "editorconfig", "lock"].includes(ext) || name === ".editorconfig")
    return (toml ??= new LanguageSupport(StreamLanguage.define(tomlParser)));
  if (["sh", "bash", "zsh", "env"].includes(ext) || [".bashrc", ".zshrc", ".profile", ".env"].includes(name))
    return (shell ??= new LanguageSupport(StreamLanguage.define(shellParser)));
  if (name === "makefile" || name === "gnumakefile" || ext === "mk")
    return (make ??= new LanguageSupport(StreamLanguage.define(makeParser)));
  return null;
}
