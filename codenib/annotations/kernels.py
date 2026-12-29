# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The GPU kernels a change is compiled into.

A function shared by several kernels is quick to edit and slow to check: the
kernel one has in mind may gain while another, built from the same header,
loses. This follows an edited function up through the functions that call it
to the kernels it ends in, and counts the files that build each, so a person
knows what to measure before keeping the change.

It reads the source, not a build: the names in the files, the functions the
grammar finds around them, and which file includes which. The symbol graph,
where there is one, settles names that several files define. Calls inside
templates, which a compiler's index leaves out until they are instantiated,
are found by name.
"""

from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from .crew_plan import Uses, _is_code
from .reach import MAX_CHANGED, changed_lines

#: Files a GPU compiler is given, each a build of the kernels it reaches.
UNITS = (".cu", ".metal")
#: Files that can hold a kernel, or a function on the way to one.
SOURCES = (
    *UNITS,
    *(".cuh", ".h", ".hh", ".hpp", ".hxx"),
    *(".c", ".cc", ".cpp", ".cxx"),
)
#: Functions followed for one change, and lines read for one round of them.
MAX_FOLLOWED = 400
MAX_LINES = 20_000
#: Seconds spent on one change: in a very large project a common name leads
#: everywhere, and a person waits for the answer.
MAX_SECONDS = 8.0
#: Kernels listed for one change.
MAX_KERNELS = 24
#: A name defined in more files than this says nothing about which is meant.
MAX_HOMES = 4

#: What marks a function as a kernel, in CUDA and in Metal.
_KERNEL = r"(?:__global__|\bkernel\b(?=[^;{}()]*\bvoid\b)|\[\[\s*kernel\b)"
_DEFINE = re.compile(r"^[ \t]*#[ \t]*define[ \t]+(\w+)\(([^)]*)\)((?:.*\\\n)*.*)", re.M)
_DEFINES = re.compile(r"[ \t]*#[ \t]*define\b")
_INCLUDE = re.compile(r'^[ \t]*#[ \t]*include[ \t]*[<"]([^>"\n]+)[>"]', re.M)
#: Metal makes a kernel of a template and names it, outside any function:
#: ``template [[host_name("sum_4")]] kernel sum_t sum<4>;``
_NAMED = re.compile(
    r"^[ \t]*template\s*\[\[\s*host_name\(\"(\w+)\"\)\s*\]\]"
    r"[^;{}<]*?(\w+)\s*<[^;{}]*;",
    re.M,
)

#: A function, as ``(file, first line, last line, name, class)``.
Function = Tuple[str, int, int, str, str]


@dataclass
class _File:
    text: str = ""
    lines: List[str] = field(default_factory=list)
    macros: List[Function] = field(default_factory=list)
    #: Read when first asked for: finding them takes the grammar.
    functions: Optional[List[Function]] = None


class _Source:
    """The project's C++ and kernel files, each read when it is first met."""

    def __init__(
        self,
        root: Path,
        graph: Optional[Callable[[], Optional[Uses]]],
        until: float,
        texts: Optional[Mapping[str, str]] = None,
    ):
        self.root = root
        #: What some files are to be read as, such as what they were before.
        self.texts = texts or {}
        self.until = until
        #: The symbol graph takes a while to load, and most names need none.
        self.graph = graph
        self._asked = False
        self._uses: Optional[Uses] = None
        #: False once something was left unread: more kernels may be found.
        self.whole = True
        # A file the agent made is in no commit yet.
        listed = self.git("ls-files", "-zco", "--exclude-standard").split("\0")
        self.tracked = {f for f in listed if f.endswith(SOURCES)}
        self._named: Dict[str, List[str]] = {}
        for path in sorted(self.tracked):
            self._named.setdefault(PurePosixPath(path).name, []).append(path)
        self._files: Dict[str, _File] = {}
        self._includes: Dict[str, List[str]] = {}
        self._reads: Dict[str, Set[str]] = {}
        #: Each macro, with the files its body needs. A macro stands between
        #: two functions as a third would, but it is written in one file and
        #: may only make sense in another, which includes them.
        self._macros: Dict[Function, Set[str]] = {}
        #: The template each of Metal's named kernels is made of.
        self.template: Dict[Function, str] = {}
        self._makers: Optional[Dict[str, int]] = None

    def git(self, *args: str) -> str:
        try:
            done = subprocess.run(
                ["git", "-C", str(self.root), *args],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=20,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.TimeoutExpired):
            self.whole = False
            return ""
        return done.stdout

    def lines_with(self, *names: str) -> List[Tuple[str, int, str]]:
        """Each line that holds one of these words: ``(path, line, text)``."""

        words = [part for name in names for part in ("-e", name)]
        found = []
        for hit in self.git("grep", "--untracked", "-nwzIF", *words).splitlines():
            path, _, rest = hit.partition("\0")
            number, _, text = rest.partition("\0")
            if number.isdigit():
                found.append((path, int(number), text))
        return found

    def has_kernels(self) -> bool:
        return any(path.endswith(UNITS) for path in self.tracked)

    def file(self, path: str) -> _File:
        if path not in self._files:
            try:
                text = self.texts.get(path)
                if text is None:
                    text = (self.root / path).read_text("utf-8", errors="replace")
            except OSError:
                text = ""
            read = _File(text, text.split("\n"))
            for match in _DEFINE.finditer(text) if "#" in text else ():
                start = text.count("\n", 0, match.start()) + 1
                end = start + match.group(0).count("\n")
                read.macros.append((path, start, end, match.group(1), ""))
            self._macros.update((macro, set()) for macro in read.macros)
            self._files[path] = read
        return self._files[path]

    def functions(self, path: str) -> List[Function]:
        """The functions, macros and named kernels a file holds."""

        read = self.file(path)
        if read.functions is None:
            read.functions = [*self._functions(path), *read.macros]
        return read.functions

    def _functions(self, path: str) -> List[Function]:
        from ..memory.symbols import bare, qualified, source_spans

        found = []
        for start, end, node in source_spans(path, self._files[path].text):
            if not node.endswith("()"):
                continue  # a class, a macro: what holds a call is a function
            # The grammar may leave a type before the name: ``pick_t pick``.
            name = bare(node).split()[-1] if bare(node).split() else ""
            owner = qualified(node).rpartition(".")[0]
            made = self.makers().get(name)
            if made is not None:
                name = self._argument(path, start, made) or name
            elif name.startswith("__"):
                # ``__launch_bounds__(128) __global__ void run(``: the grammar
                # takes the attribute for the name.
                head = " ".join(self._files[path].lines[start - 1 : start + 4])
                said = re.search(r"\bvoid\s+(\w+)\s*\(", head)
                name = said.group(1) if said else name
            found.append((path, start, end, name, owner.rpartition(".")[2]))
        text = self._files[path].text
        for match in _NAMED.finditer(text) if "host_name" in text else ():
            start = text.count("\n", 0, match.start()) + 1
            end = start + match.group(0).count("\n")
            named = (path, start, end, match.group(1), "")
            self.template[named] = match.group(2)
            found.append(named)
        return found

    def makers(self) -> Dict[str, int]:
        """Macros that write a kernel's head, and which of their arguments
        is the kernel's name: ``KERNEL(name, ...) __global__ void name(...)``."""

        if self._makers is None:
            self._makers = {}
            hits = self.git("grep", "--untracked", "-lzE", "-e", "__global__|kernel")
            for path in hits.split("\0"):
                if path not in self.tracked:
                    continue
                try:
                    text = (self.root / path).read_text("utf-8", errors="replace")
                except OSError:
                    continue
                for name, given, body in _DEFINE.findall(text):
                    head = re.search(rf"{_KERNEL}[^;{{(]*?\b(\w+)\s*\(", body)
                    names = [a.strip() for a in given.split(",")]
                    if head and head.group(1) in names:
                        self._makers[name] = names.index(head.group(1))
        return self._makers

    def _argument(self, path: str, line: int, index: int) -> str:
        head = " ".join(self._files[path].lines[line - 1 : line + 3])
        given = head.partition("(")[2].split(",")
        name = given[index].strip(" )") if index < len(given) else ""
        return name if re.fullmatch(r"\w+", name) else ""

    def is_kernel(self, function: Function) -> bool:
        if function in self.template:
            return True
        if function in self._macros:
            return False
        path, start, end, _, _ = function
        lines = self.file(path).lines
        head = "\n".join(lines[start - 1 : min(end, start + 12)]).partition("{")[0]
        made = re.match(r"\s*(\w+)\s*\(", head)
        if made and made.group(1) in self.makers():
            return True
        # The qualifier may stand on the line above, where the grammar's span
        # of the function starts at its type.
        above = lines[start - 2] if start > 1 else ""
        above = "" if re.search(r"[;{}]|//|#", above) else above
        return bool(re.search(_KERNEL, f"{above}\n{head}"))

    def at(self, path: str, line: int) -> Optional[Function]:
        """The innermost function around a line."""

        around = [f for f in self.functions(path) if f[1] <= line <= f[2]]
        return min(around, key=lambda f: f[2] - f[1], default=None)

    def reads(self, path: str) -> Set[str]:
        """The project's files a file includes, itself and theirs with them."""

        if path not in self._reads:
            found, queue = {path}, [path]
            while queue:
                here = queue.pop()
                if here not in self._includes:
                    names = _INCLUDE.findall(self.file(here).text)
                    self._includes[here] = [
                        other for name in names for other in self._included(here, name)
                    ]
                new = set(self._includes[here]) - found
                found |= new
                queue.extend(new)
            self._reads[path] = found
        return self._reads[path]

    def _included(self, path: str, name: str) -> List[str]:
        parts: List[str] = []
        for part in (*PurePosixPath(path).parent.parts, *PurePosixPath(name).parts):
            if part == ".." and parts:
                parts.pop()
            elif part not in (".", ".."):
                parts.append(part)
        beside = "/".join(parts)
        if beside in self.tracked:
            return [beside]
        tail = "/" + "/".join(p for p in PurePosixPath(name).parts if p != "..")
        same = self._named.get(PurePosixPath(name).name, [])
        return [p for p in same if f"/{p}".endswith(tail)]

    def callers(
        self, functions: Iterable[Function]
    ) -> Dict[Function, List[Tuple[str, int, Optional[Function]]]]:
        """Where each function is used: ``(path, line, the function there)``."""

        wanted: Dict[str, List[Function]] = {}
        for function in functions:
            if function in self.template:
                continue  # the host asks for it by name: nothing calls it
            if len(function[3]) > 2 and not function[3].startswith("operator"):
                wanted.setdefault(function[3], []).append(function)
        found: Dict[Function, List[Tuple[str, int, Optional[Function]]]] = {}
        if not wanted:
            return found
        hits = self.lines_with(*sorted(wanted))
        self.whole = self.whole and len(hits) <= MAX_LINES
        for path, line, text in hits[:MAX_LINES]:
            if time.monotonic() > self.until:
                self.whole = False
                break
            if path not in self.tracked:
                continue
            if not _is_code(text) and not _DEFINES.match(text):
                continue
            macro = next(
                (m for m in self.file(path).macros if m[1] <= line <= m[2]), None
            )
            for name in set(re.findall(r"\w+", text)) & wanted.keys():
                for function in wanted[name]:
                    if macro is None and function[0] not in self.reads(path):
                        continue
                    user = macro or self.at(path, line)
                    if self._means(path, line, user, function):
                        if user is not None and user in self._macros:
                            needs = self._macros.get(function) or {function[0]}
                            self._macros[user] |= needs
                        found.setdefault(function, []).append((path, line, user))
        return found

    def _used(self, path: str, name: str) -> Iterable[Tuple[str, int]]:
        """Where the symbol graph saw a function used."""

        if self.graph is not None and not self._asked:
            self._asked, self._uses = True, self.graph()
        return (
            self._uses(f"{path}:{name}()") if self._uses is not None else None
        ) or ()

    def _means(
        self, path: str, line: int, user: Optional[Function], function: Function
    ) -> bool:
        """Whether a name on a line is this function and is used there."""

        home, start, _, name, owner = function
        if user is not None:
            if user == function:
                return False  # it calls itself, or this is its own head
            if user[3] == name and line < user[1] + 8:
                head = "\n".join(self.file(path).lines[user[1] - 1 : line])
                if "{" not in head:
                    return False  # another function's head, of the same name
        if user is not None and user in self._macros:
            return True  # judged where the macro is used
        if home not in self.reads(path):
            return False
        needs = self._macros.get(function)
        if needs and not needs & self.reads(path):
            return False
        text = self.file(path).text
        if owner and path != home and not re.search(rf"\b{owner}\b", text):
            return False  # a method of a class this file never names
        homes = {
            f
            for f in self.reads(path)
            if name in self.file(f).text
            and any(other[3] == name for other in self.functions(f))
        }
        if path in homes and path != home:
            return False
        if len(homes) < 2:
            return True
        # The graph leaves out calls in templates that nothing instantiates, so
        # its silence rules nothing out: only what it says of another does.
        here = (path, line)
        other = any(here in self._used(f, name) for f in homes - {home})
        if other and here not in self._used(home, name):
            return False
        if len(homes) > MAX_HOMES:
            self.whole = False
            return False
        return True


def has_kernels(root: Path) -> bool:
    """Whether the project has a file a GPU compiler is given."""

    return _Source(Path(root), None, time.monotonic() + MAX_SECONDS).has_kernels()


def places_named(root: Path, name: str) -> List[Tuple[str, int]]:
    """Where the project defines a function, as ``(path, line)``; ``name`` may
    carry its class, as in ``Softmax::rescale``."""

    source = _Source(Path(root), None, time.monotonic() + MAX_SECONDS)
    owner, _, bare = name.rpartition("::")
    if not re.fullmatch(r"\w+", bare):
        return []
    owner = owner.rpartition("::")[2]
    files = {path for path, _, _ in source.lines_with(bare)} & source.tracked
    return [
        (path, function[1])
        for path in sorted(files)
        for function in source.functions(path)
        if function[3] == bare and owner in ("", function[4])
    ]


def kernels(
    root: Path,
    hunks: Iterable[Mapping[str, Any]],
    graph: Optional[Callable[[], Optional[Uses]]] = None,
) -> Dict[str, Any]:
    """The kernels the functions a change edited are compiled into.

    ``{"kernels", "whole"}``; ``whole`` is false when a limit was met and there
    may be more. ``graph`` loads who uses a symbol, when a name needs it. Of
    each kernel:

    - ``name``, ``path``, ``line``;
    - ``unused``: nothing starts it;
    - ``builds``: how many files, or named kernels of one template, build it; 0
      for one that is unused;
    - ``uses``: the edited function it runs, with ``by``, the functions between
      the two from the kernel down, and ``at``, the ``{"path", "line"}`` where
      the last of them uses it.
    """

    nothing: Dict[str, Any] = {"kernels": [], "whole": True}

    edits: Dict[str, List[int]] = {}
    for hunk in hunks:
        path = str(hunk["path"])
        if path.endswith(SOURCES):
            edits.setdefault(path, []).extend(changed_lines(hunk))
    if not edits:
        return nothing
    source = _Source(Path(root), graph, time.monotonic() + MAX_SECONDS)
    if not source.has_kernels():
        return nothing
    edited = {
        function
        for path, lines in edits.items()
        if path in source.tracked
        for line in lines
        if (function := source.at(path, line))
    }
    start = sorted(edited)[:MAX_CHANGED]
    source.whole = source.whole and len(edited) <= MAX_CHANGED

    # Upward, a round for each step away from the edit. ``down`` is the way
    # back: which function was used, and where.
    down: Dict[Function, Tuple[Function, str, int]] = {}
    users: Dict[Function, Set[Function]] = {}
    built: Dict[Function, Set[str]] = {}
    seen, level = set(start), list(start)
    while level and len(seen) < MAX_FOLLOWED and time.monotonic() < source.until:
        found = source.callers(level)
        after: List[Function] = []
        for function in level:
            if function[0].endswith(UNITS):
                built.setdefault(function, set()).add(function[0])
            for path, line, user in found.get(function, ()):
                if path.endswith(UNITS):
                    built.setdefault(function, set()).add(path)
                if user is None:
                    continue
                users.setdefault(function, set()).add(user)
                if user not in seen:
                    seen.add(user)
                    down[user] = (function, path, line)
                    after.append(user)
        level = after
    source.whole = source.whole and not level

    # Metal's named kernels are listed as the template they are made of.
    named: Dict[str, List[Function]] = {}
    for function in sorted(seen & source.template.keys()):
        named.setdefault(source.template[function], []).append(function)

    listed = []
    for kernel in seen:
        made = named.get(source.template.get(kernel, kernel[3]), [])
        if not source.is_kernel(kernel) or (kernel in made and kernel != made[0]):
            continue
        if kernel in made and any(f[3] == source.template[kernel] for f in seen):
            continue
        files: Set[str] = set()
        above, queue = {kernel}, [kernel]
        while queue:
            here = queue.pop()
            files |= built.get(here, set())
            more = users.get(here, set()) - above
            above |= more
            queue.extend(more)
        files = {path for path in files if kernel[0] in source.reads(path)}
        way: List[str] = []
        step = kernel
        at = {"path": kernel[0], "line": kernel[1]}
        while step in down:
            step, path, line = down[step]
            at = {"path": path, "line": line}
            way.append(step[3])
        unused = _is_unused(source, kernel)
        listed.append(
            {
                "name": source.template.get(kernel, kernel[3]),
                "path": kernel[0],
                "line": kernel[1],
                "builds": 0 if unused else len(made) or len(files),
                "unused": unused,
                "by": way[:-1],
                "uses": step[3],
                "at": at,
            }
        )
    listed.sort(key=lambda k: (k["unused"], -k["builds"], k["name"], k["path"]))
    return {
        "kernels": listed[:MAX_KERNELS],
        "whole": source.whole and len(listed) <= MAX_KERNELS,
    }


def _is_unused(source: _Source, kernel: Function) -> bool:
    """Whether nothing but its own head names a CUDA kernel. The host asks for
    a Metal one by a string, often put together as it runs, so of those this
    says nothing."""

    if "__global__" not in source.file(kernel[0]).text:
        return False
    return not any(
        _is_code(text)
        for path, line, text in source.lines_with(kernel[3])
        if path != kernel[0] or not kernel[1] - 1 <= line <= kernel[2]
    )
