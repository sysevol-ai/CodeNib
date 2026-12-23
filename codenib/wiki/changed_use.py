# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Documents that still use something a change altered.

Two things a document can show that a change makes wrong although every name
in it still exists: a keyword argument a Python function or class no longer
takes, and a command-line option no program defines any more. A wrong warning
is worse than a missed one, so whatever could mean something else is left out.
"""

from __future__ import annotations

import ast
import builtins
import re
import subprocess
import textwrap
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

#: ``(document path, line, text, reason)``.
Finding = Tuple[str, int, str, str]

_PYTHON_TAGS = {"python", "py", "python3", "pycon", "ipython"}
_SHELL_TAGS = {"", "sh", "bash", "shell", "zsh", "console", "shell-session", "text"}
#: Decorators that leave a signature as it is written.
_PLAIN_DECORATORS = {
    "staticmethod",
    "classmethod",
    "abstractmethod",
    "lru_cache",
    "cache",
    "override",
    "final",
    "dataclass",
}
_NOT_CODE = (".md", ".markdown", ".mdx", ".rst")
_DEF = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@dataclass
class _Def:
    name: str
    path: str
    kind: str  # "function" or "class"
    owner: str  # the class a method is in, "" at module level
    nested: bool  # inside a function
    #: The names a call may pass by keyword; None when that cannot be told.
    params: Optional[Set[str]]
    open: bool  # takes ``**kwargs``


def _parse(source: str) -> Optional[ast.Module]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _read(root: Path, path: str) -> str:
    try:
        return (root / path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _dotted(node: ast.AST) -> str:
    parts: List[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    return ".".join([node.id, *reversed(parts)])


def _decorator(node: ast.expr) -> str:
    return _dotted(node.func if isinstance(node, ast.Call) else node).split(".")[-1]


def _signature(node: ast.AST, method: bool) -> Tuple[Optional[Set[str]], bool]:
    """The keyword names, and whether there is ``**kwargs``."""

    decorators = [_decorator(d) for d in node.decorator_list]
    if any(d not in _PLAIN_DECORATORS for d in decorators):
        return None, False
    args = node.args
    positional = [*args.posonlyargs, *args.args]
    if method and "staticmethod" not in decorators:
        positional = positional[1:]
    kept = {a.arg for a in positional}
    named = {a.arg for a in args.args if a.arg in kept}
    named.update(a.arg for a in args.kwonlyargs)
    return named, args.kwarg is not None


def _statements(node: ast.AST) -> Iterator[ast.AST]:
    """The statements right under ``node``. Definitions, imports and
    assignments are statements, so no expression need be visited."""

    for field in ("body", "orelse", "finalbody", "handlers", "cases"):
        yield from getattr(node, field, ())


def _definitions(tree: ast.Module, path: str) -> Iterator[_Def]:
    def walk(node: ast.AST, owner: str, nested: bool) -> Iterator[_Def]:
        for child in _statements(node):
            if not isinstance(child, _DEF):
                yield from walk(child, owner, nested)
                continue
            if isinstance(child, ast.ClassDef):
                params, open_ = None, False
                own = {
                    n.name: n
                    for n in child.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                }
                plain = all(
                    _decorator(d) in _PLAIN_DECORATORS for d in child.decorator_list
                )
                if plain and not child.keywords and "__new__" not in own:
                    if "__init__" in own:
                        params, open_ = _signature(own["__init__"], True)
                yield _Def(child.name, path, "class", owner, nested, params, open_)
                yield from walk(child, child.name, nested)
            else:
                params, open_ = _signature(child, bool(owner))
                yield _Def(child.name, path, "function", owner, nested, params, open_)
                yield from walk(child, "", True)

    return walk(tree, "", False)


class _Modules:
    """Which imported modules are the repository's own."""

    def __init__(self, files: Sequence[str]) -> None:
        self.roots: Set[str] = set()
        for path in files:
            if path.endswith((".py", ".pyi")):
                parts = path.rsplit(".", 1)[0].split("/")
                self.roots.update(parts)

    def own(self, node: ast.ImportFrom) -> bool:
        return bool(node.level) or (node.module or "").split(".")[0] in self.roots


def _foreign_bindings(tree: ast.Module, modules: _Modules) -> Set[str]:
    """Names this code gives to something that is not a definition of ours."""

    bound: Set[str] = set()

    def walk(node: ast.AST) -> None:
        for child in _statements(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue  # what a function binds stays in it
            if isinstance(child, ast.ImportFrom):
                for alias in child.names:
                    if not modules.own(child) or alias.asname not in (None, alias.name):
                        bound.add(alias.asname or alias.name)
            elif isinstance(child, ast.Import):
                bound.update(a.asname for a in child.names if a.asname)
            else:
                targets = list(getattr(child, "targets", ()))  # =, del
                targets.append(getattr(child, "target", None))  # +=, :, for
                targets.extend(i.optional_vars for i in getattr(child, "items", ()))
                for target in targets:
                    for name in ast.walk(target) if target else ():
                        if isinstance(name, ast.Name) and isinstance(
                            name.ctx, ast.Store
                        ):
                            bound.add(name.id)
            walk(child)

    walk(tree)
    return bound


def _grep(root: Path, args: Sequence[str]) -> Optional[List[str]]:
    """``git grep`` lines; None when the search did not work."""

    ran = subprocess.run(
        ["git", "grep", "-I", "--untracked", *args],
        cwd=root,
        capture_output=True,
        text=True,
        errors="replace",
    )
    return ran.stdout.splitlines() if ran.returncode in (0, 1) else None


# -- keyword arguments --------------------------------------------------------


@dataclass
class _Lost:
    target: _Def
    args: Set[str]


def _lost_arguments(
    before: Path,
    after: Path,
    old_files: Sequence[str],
    changed: Set[str],
    modules: _Modules,
) -> Dict[str, _Lost]:
    """By name: the only definition of it, and the keyword arguments the
    change took from it."""

    old: Dict[str, List[_Def]] = defaultdict(list)
    for path in old_files:
        tree = _parse(_read(before, path)) if path.endswith(".py") else None
        for found in _definitions(tree, path) if tree else ():
            old[found.name].append(found)
    maybe = {
        name: defs[0]
        for name, defs in old.items()
        if len(defs) == 1
        and defs[0].params
        and not defs[0].nested
        and not name.startswith("__")
        and not hasattr(builtins, name)
    }
    if not maybe:
        return {}
    # Most definitions did not change: settle those from the changed files
    # alone, before searching the whole tree.
    near: Dict[str, List[_Def]] = defaultdict(list)
    for path in changed:
        tree = _parse(_read(after, path)) if path.endswith(".py") else None
        for found in _definitions(tree, path) if tree else ():
            near[found.name].append(found)
    lost: Dict[str, _Lost] = {}
    for name, was in maybe.items():
        now = near.get(name, [])
        if len(now) != 1:
            continue
        new = now[0]
        if new.params is None or new.open or new.nested:
            continue
        if (new.kind, new.owner) != (was.kind, was.owner):
            continue
        gone = was.params - new.params
        if gone:
            lost[name] = _Lost(new, gone)
    if not lost:
        return {}
    # A name defined twice is out, and lines say that without parsing a file.
    words = [arg for name in lost for arg in ("-e", name)]
    lines = _grep(after, ["-hwF", *words, "--", "*.py", "*.pyi"])
    if lines is None:
        return {}
    either = "|".join(lost)
    definition = re.compile(rf"^\s*(?:async +)?(?:def|class) +({either})\b")
    defined = Counter(m.group(1) for m in map(definition.search, lines) if m)
    lost = {name: item for name, item in lost.items() if defined[name] == 1}
    if not lost:
        return {}

    words = [arg for name in lost for arg in ("-e", name)]
    paths = _grep(after, ["-lwF", *words, "--", "*.py", "*.pyi"])
    if paths is None:
        return {}
    count: Counter = Counter()
    taken: Set[str] = set()
    for path in paths:
        source = _read(after, path)
        tree = _parse(source)
        if tree is None:
            # What cannot be read may define it.
            taken.update(
                name for name in lost if re.search(rf"\b(def|class)\s+{name}\b", source)
            )
            continue
        for found in _definitions(tree, path):
            count[found.name] += 1
        taken |= _foreign_bindings(tree, modules)
    return {
        name: item
        for name, item in lost.items()
        if count[name] == 1 and name not in taken
    }


# -- code in documents --------------------------------------------------------


def _snippets(text: str, rst: bool) -> Iterator[Tuple[Optional[str], int, str]]:
    """``(language, first line, code)`` of each block of code in a document;
    a span of code within a line has the language None."""

    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        fence = None if rst else re.match(r"\s*(`{3,}|~{3,})\s*\{?\.?([\w+-]*)", line)
        if fence:
            mark, body = fence.group(1), []
            start = i + 2
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(mark):
                body.append(lines[i])
                i += 1
            yield fence.group(2).lower(), start, textwrap.dedent("\n".join(body))
            i += 1
            continue
        block = (
            re.match(r"(\s*)\.\.\s+(?:code-block|code|sourcecode)::\s*(\S*)", line)
            if rst
            else None
        )
        literal = rst and not block and line.rstrip().endswith("::")
        if block or (literal and not line.lstrip().startswith("..")):
            indent = len(line) - len(line.lstrip())
            j = i + 1
            while j < len(lines) and (
                not lines[j].strip() or re.match(r"\s*:[\w-]+:", lines[j])
            ):
                j += 1
            start, body = j + 1, []
            while j < len(lines) and (
                not lines[j].strip() or len(lines[j]) - len(lines[j].lstrip()) > indent
            ):
                body.append(lines[j])
                j += 1
            if body:
                tag = block.group(2).lower() if block else ""
                yield tag, start, textwrap.dedent("\n".join(body))
                i = j
                continue
        for span in re.finditer(r"(`+)([^`\n]+)\1", line):
            yield None, i + 1, span.group(2).strip()
        i += 1


def _python(code: str) -> Optional[ast.Module]:
    if code.lstrip().startswith(">>>"):
        kept = [re.match(r"\s*(?:>>>|\.\.\.) ?(.*)", x) for x in code.split("\n")]
        code = "\n".join(m.group(1) if m else "" for m in kept)
    return _parse(code)


def _module_names(path: str) -> Set[str]:
    parts = path[: -len(".py")].split("/")
    if parts[-1] == "__init__":
        parts.pop()
    if parts[:1] == ["src"]:
        parts = parts[1:]
    names = set()
    for i in range(len(parts)):
        names.add(".".join(parts[i:]))  # pricing, shop.pricing
    for i in range(1, len(parts)):
        names.add(".".join(parts[:i]))  # shop, which may re-export it
    return names


def _calls_it(
    call: ast.Call, name: str, target: _Def, instances: Set[str], bound: Set[str]
) -> bool:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id == name and not target.owner
    if not isinstance(func, ast.Attribute) or func.attr != name:
        return False
    base = func.value
    modules = _module_names(target.path)
    if target.owner:
        # A method: only where the object is known to be of its class.
        made = isinstance(base, ast.Call)
        said = _dotted(base.func if made else base)
        if not made and said in instances:
            return True
        module, _, last = said.rpartition(".")
        return last == target.owner and (not module or module in modules)
    said = _dotted(base)
    return said in modules and said.split(".")[0] not in bound


def _argument_findings(
    path: str,
    snippets: Sequence[Tuple[Optional[str], int, str]],
    lost: Mapping[str, _Lost],
    modules: _Modules,
) -> Iterator[Finding]:
    parsed = [
        (lang, start, _python(code))
        for lang, start, code in snippets
        if lang is None or lang == "" or lang in _PYTHON_TAGS
    ]
    bound: Set[str] = set()  # names the document gives to something of its own
    instances: Dict[str, Set[str]] = defaultdict(set)  # class -> variables
    for _, _, tree in parsed:
        if tree is None:
            continue
        bound |= _foreign_bindings(tree, modules)
        bound |= {n.name for n in ast.walk(tree) if isinstance(n, _DEF)}
        bound |= {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                made = _dotted(node.value.func).split(".")[-1]
                instances[made].update(
                    t.id for t in node.targets if isinstance(t, ast.Name)
                )
    for _, start, tree in parsed:
        for node in ast.walk(tree) if tree else ():
            if not isinstance(node, ast.Call):
                continue
            for name, item in lost.items():
                target = item.target
                if name in bound or target.owner in bound:
                    continue
                known = instances.get(target.owner, set())
                if not _calls_it(node, name, target, known, bound):
                    continue
                for keyword in node.keywords:
                    if keyword.arg in item.args:
                        yield (
                            path,
                            start + keyword.lineno - 1,
                            f"{keyword.arg}=",
                            f"passes {keyword.arg}= to {name}(), "
                            "which no longer takes it",
                        )


# -- command-line options -----------------------------------------------------


def _calls(node: ast.AST) -> Iterator[ast.Call]:
    """The calls that stand as a statement, a value or a decorator, which is
    how options are defined; far quicker than visiting every expression."""

    for child in _statements(node):
        for said in (*getattr(child, "decorator_list", ()), getattr(child, "value", 0)):
            if isinstance(said, ast.Call):
                yield said
        yield from _calls(child)


def _imports(node: ast.AST) -> Iterator[ast.AST]:
    for child in _statements(node):
        if isinstance(child, (ast.Import, ast.ImportFrom)):
            yield child
        else:
            yield from _imports(child)


def _options(tree: ast.Module) -> Dict[str, bool]:
    """The ``--options`` argparse or click define here; True for argparse."""

    click: Set[str] = set()  # what says click.option here
    for node in _imports(tree):
        if isinstance(node, ast.Import):
            click.update(
                f"{a.asname or a.name}.option"
                for a in node.names
                if a.name in ("click", "rich_click")
            )
        elif isinstance(node, ast.ImportFrom) and node.module == "click":
            click.update(a.asname or a.name for a in node.names if a.name == "option")
    found: Dict[str, bool] = {}
    for node in _calls(tree):
        argparse = (
            isinstance(node.func, ast.Attribute) and node.func.attr == "add_argument"
        )
        if not argparse and _dotted(node.func) not in click:
            continue
        flags = [
            flag.strip()
            for arg in node.args
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
            for flag in ((arg.value,) if argparse else arg.value.split("/"))
        ]
        flags = [f for f in flags if re.fullmatch(r"--[\w][\w-]*", f)]
        if argparse and any(
            k.arg == "action" and _dotted(k.value).endswith("BooleanOptionalAction")
            for k in node.keywords
        ):
            flags += [f"--no-{f[2:]}" for f in flags]
        found.update(dict.fromkeys(flags, argparse))
    return found


#: A definition whose name has a hole in it: an f-string, ``%``, ``+``.
_BUILT = re.compile(
    r"""(?:add_argument|option)\(\s*[fF]?(["'])(--[^"'\n]*)\1(\s*(?:\+|%|\.format))?"""
)
_HOLE = re.compile(r"\{[^}]*\}|%(?:\([^)]*\))?[sdr]")


def _built_flags(after: Path) -> Optional[List[re.Pattern]]:
    """Patterns of the option names that code puts together when it runs."""

    paths = _grep(
        after,
        [
            "-lE",
            "-e",
            r"""["']--[^"']*[{%]|["']--[A-Za-z0-9_-]*["'] *[+.]""",
            "--",
            "*.py",
        ],
    )
    if paths is None:
        return None
    patterns = []
    for path in paths:
        for _, literal, joined in _BUILT.findall(_read(after, path)):
            for flag in literal.split("/"):
                parts = _HOLE.split(flag)
                if len(parts) == 1 and not joined:
                    continue
                pattern = r"[\w-]*".join(map(re.escape, parts))
                patterns.append(re.compile(pattern + (r"[\w-]*" if joined else "")))
    return patterns


def _may_define_options(source: str) -> bool:
    said = ("add_argument", "import click", "from click", "rich_click")
    return any(word in source for word in said)


#: What a file says when it uses a library that makes options from the names
#: of parameters or fields.
_DERIVES = (
    *(
        f"{verb} {module}"
        for module in ("typer", "fire", "tyro", "simple_parsing", "jsonargparse")
        for verb in ("import", "from")
    ),
    "HfArgumentParser",
    "CliApp",
)


def _derived(after: Path, flags: Sequence[str]) -> Set[str]:
    """Options such a library may still make; all of them if unsure."""

    said_so = [arg for text in _DERIVES for arg in ("-e", text)]
    used = _grep(after, ["-lwF", *said_so, "--", "*.py"])
    if used == []:
        return set()
    names = {flag[2:].replace("-", "_"): flag for flag in flags}
    words = [arg for name in names for arg in ("-e", name)]
    said = None if used is None else _grep(after, ["-ohwF", *words, "--", "*.py"])
    return set(flags) if said is None else {names[n] for n in said if n in names}


def _removed_options(
    before: Path, after: Path, old_files: Sequence[str], changed: Set[str]
) -> Dict[str, List[str]]:
    """Options the change took out that nothing defines any more, each with
    the files that defined it."""

    gone: Dict[str, List[str]] = defaultdict(list)
    abbreviates: Set[str] = set()
    for path in old_files:
        if not path.endswith(".py"):
            continue
        source = _read(before, path)
        if not _may_define_options(source):
            continue
        tree = _parse(source)
        for flag, argparse in _options(tree).items() if tree else ():
            gone[flag].append(path)
            if argparse:
                abbreviates.add(flag)
    for path in changed if gone else ():
        source = _read(after, path) if path.endswith(".py") else ""
        tree = _parse(source) if _may_define_options(source) else None
        for flag in _options(tree) if tree else ():
            gone.pop(flag, None)
    if not gone:
        return {}
    words = [arg for flag in gone for arg in ("-e", flag)]
    named = _grep(after, ["-nF", *words])
    if named is None:
        return {}
    any_of = re.compile("|".join(map(re.escape, gone)))
    kept: Set[str] = set()
    for line in named:
        path, _, rest = line.partition(":")
        text = rest.partition(":")[2]
        if path.lower().endswith(_NOT_CODE) or not any_of.search(text):
            continue
        for flag in gone:
            if path.endswith((".py", ".pyi")):
                # argparse also takes the start of a longer option.
                end = r"[\w-]*" if flag in abbreviates else r"(?![\w-])"
                said = rf"""["'/]{flag}{end}(?=["'/ =])"""
            else:
                said = rf"(?<![\w-]){flag}(?![\w-])"
            if re.search(said, text):
                kept.add(flag)
    built = _built_flags(after)
    if built is None:
        return {}
    rest = [flag for flag in gone if flag not in kept]
    kept |= _derived(after, rest) if rest else set()
    return {
        flag: paths
        for flag, paths in gone.items()
        if flag not in kept and not any(p.fullmatch(flag) for p in built)
    }


def _programs(before: Path, after: Path, paths: Sequence[str]) -> Set[str]:
    """The ways a command can name the programs these files belong to."""

    names: Set[str] = set()
    packages: Set[str] = set()
    for path in paths:
        names.add(path)
        parts = path[: -len(".py")].split("/")
        if parts[:1] == ["src"]:
            parts = parts[1:]
        packages.add(parts[0])
        if parts[-1] not in ("__main__", "__init__"):
            names.add(".".join(parts))
        for i in range(len(parts)):
            folder = "/".join(path.split("/")[: -(i + 1)])
            if folder and (before / folder / "__main__.py").is_file():
                names.add(".".join(parts[: -(i + 1)]))
        source = _read(before, path)
        tree = _parse(source) if "prog=" in source else None
        for node in ast.walk(tree) if tree else ():
            if isinstance(node, ast.keyword) and node.arg == "prog":
                if isinstance(node.value, ast.Constant):
                    names.add(str(node.value.value).split()[0])
    entry = re.compile(r"""([\w.-]+)["']?\s*=\s*["']?([\w.]+):[\w.]+""")
    for root in (before, after):
        for config in ("pyproject.toml", "setup.py", "setup.cfg"):
            for name, module in entry.findall(_read(root, config)):
                if module.split(".")[0] in packages:
                    names.add(name)
    return names


def _commands(code: str) -> Iterator[Tuple[int, List[str]]]:
    """``(line offset, words)`` of each command in a block of shell."""

    held: List[str] = []
    first = 0
    for offset, line in enumerate(code.split("\n")):
        if not held:
            first = offset
        stripped = line.rstrip()
        if stripped.endswith("\\"):
            held.extend((offset, w) for w in stripped[:-1].split())
            continue
        for word in stripped.split():
            if word.startswith("#"):
                break  # a comment, to the end of the line
            held.append((offset, word))
        words: List[Tuple[int, str]] = []
        for at, word in [*held, (first, ";")]:
            if word in ("&&", "||", "|", ";"):
                if words:
                    yield words[0][0], words
                words = []
            else:
                words.append((at, word))
        held = []


def _program(words: Sequence[str]) -> Optional[str]:
    """What a command runs; "" when it is only options, None when unclear."""

    rest = list(words)
    while rest and (rest[0] in ("$", ">", "sudo", "time", "nohup", "exec", "env")):
        rest.pop(0)
    while rest and re.match(r"[A-Za-z_]\w*=", rest[0]):
        rest.pop(0)
    if rest[:1] and rest[0] in ("uv", "poetry", "pipenv", "pdm", "hatch"):
        if rest[1:2] != ["run"]:
            return rest[0]
        rest = rest[2:]
        if not rest or rest[0].startswith("-"):
            return None
    if not rest:
        return None
    if rest[0].startswith(("-", "[")):
        return ""
    if re.fullmatch(r"(.*/)?python[\d.]*", rest[0]):
        rest = rest[1:]
        while rest and rest[0].startswith("-") and rest[0] != "-m":
            rest.pop(0)
        if rest[:1] == ["-m"]:
            rest = rest[1:]
    return rest[0] if rest else None


def _ours(program: str, names: Set[str]) -> bool:
    program = program.removeprefix("./")
    return program in names or (
        program.endswith(".py") and any(n.endswith("/" + program) for n in names)
    )


def _option_findings(
    path: str,
    snippets: Sequence[Tuple[Optional[str], int, str]],
    removed: Mapping[str, Set[str]],
) -> Iterator[Finding]:
    commands = [
        (start + offset, words)
        for lang, start, code in snippets
        if lang is None or lang in _SHELL_TAGS
        for offset, words in _commands(code)
    ]
    programs = [_program([w for _, w in words]) for _, words in commands]
    for flag, names in removed.items():
        said = re.compile(rf"\[?{flag}(?![\w-]).*")
        shown = [
            (start, words, program)
            for (start, words), program in zip(commands, programs, strict=True)
            if any(said.fullmatch(w) for _, w in words)
        ]
        # An option on its own is ours only in a document that runs our
        # program and shows no other program taking it.
        runs = any(p and _ours(p, names) for p in programs)
        foreign = any(p and not _ours(p, names) for _, _, p in shown)
        for start, words, program in shown:
            if program is None or (program and not _ours(program, names)):
                continue
            if not program and (foreign or not runs):
                continue
            first = words[0][0]
            for at, word in words:
                if said.fullmatch(word):
                    yield (
                        path,
                        start + at - first,
                        flag,
                        f"shows {flag}, which is no longer an option",
                    )


def changed_use(
    before: Path,
    after: Path,
    hunks: Sequence[Mapping[str, Any]],
    docs: Sequence[str],
    before_files: Sequence[str],
    after_files: Sequence[str],
) -> List[Finding]:
    """What the documents ``docs`` of ``after`` use in a way this change broke."""

    changed = {str(h.get("path") or "") for h in hunks}
    now = set(after_files)
    # The files as they were: those changed, and those moved or deleted.
    old_files = [p for p in before_files if p in changed or p not in now]
    if not any(p.endswith(".py") for p in old_files):
        return []
    modules = _Modules(after_files)
    lost = _lost_arguments(before, after, old_files, changed, modules)
    flags = _removed_options(before, after, old_files, changed)
    removed = {f: _programs(before, after, paths) for f, paths in flags.items()}
    if not lost and not removed:
        return []

    words = [item.target.name for item in lost.values()] + list(removed)
    found: List[Finding] = []
    for path in docs:
        text = _read(after, path)
        if not any(word in text for word in words):
            continue
        snippets = list(_snippets(text, path.lower().endswith(".rst")))
        if lost:
            found.extend(_argument_findings(path, snippets, lost, modules))
        if removed:
            found.extend(_option_findings(path, snippets, removed))
    return found
