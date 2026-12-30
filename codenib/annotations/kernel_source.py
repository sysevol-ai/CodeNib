# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""CUDA and Metal files as syntax trees, for following data through them.

The C++ grammar knows neither language, but the words they add can be taken
out: each is replaced by as many blanks, so every line and column stays where
it was, and the words that name a memory (``device``, ``__shared__``) are kept
aside with their place. What the grammar still cannot read is left out.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

#: Where data can stand: far from the unit that computes and shared by all of
#: them, near it and shared by a group, read-only, or a thread's own.
FAR, NEAR, CONSTANT, OWN = "far", "near", "constant", "own"

#: What each language calls them.
WORDS = {
    "cuda": {FAR: "global", NEAR: "shared", CONSTANT: "constant", OWN: "registers"},
    "metal": {
        FAR: "device",
        NEAR: "threadgroup",
        CONSTANT: "constant",
        OWN: "thread",
    },
}
_NAMES = {
    "metal": {
        "device": FAR,
        "threadgroup": NEAR,
        "constant": CONSTANT,
        "thread": OWN,
    },
    "cuda": {"__shared__": NEAR, "__constant__": CONSTANT, "__device__": FAR},
}

_INNER = r"[^()]"
for _ in range(4):
    _INNER = rf"(?:[^()]|\({_INNER}*\))"
_COMMENT = re.compile(r'(")(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', re.S)
_ATTRIBUTE = re.compile(
    r"\[\[[^\[\]]*\]\]"
    rf"|\b(?:__attribute__|__launch_bounds__|__align__|alignas)\s*\({_INNER}*\)"
)
_PLAIN = re.compile(
    r"\b__(?:global|device|host|forceinline|noinline|inline|shared|constant|managed"
    r"|restrict|grid_constant)__\b"
    r"|\b(?:__restrict|__inline|CUTE_(?:HOST_)?DEVICE|CUTLASS_(?:HOST_)?DEVICE"
    r"|\w*_RESTRICT|RESTRICT)\b"
    # ``typename Traits::Layout{}`` among arguments.
    r"|\btypename\b(?=\s+\w+\s*(?:<[^<>;{}]*>\s*)?::)"
)
_METAL = re.compile(
    r"\bkernel\b(?=\s+[\w\[])|\b(?:device|threadgroup|thread|constant)\b(?=\s+[\w*&(\[])"
    r"|\b(?:coherent|restrict)\b(?=[\s*(])"
)
#: A macro alone on its line, with nothing to end it: ``ARCH_CHECK(x)``.
_ALONE = re.compile(r"\s*[A-Z][A-Z0-9_]{2,}\s*(?:\(.*\))?\s*$")
#: ``FOR_UNROLL (int i = 0; ...)``: a loop behind a macro of its own.
_LOOP_MACRO = re.compile(r"\b(?!for\b)\w*(?:FOR|for)\w*(?=\s*\([^();]*;[^;]*;)")


def _blank(match: "re.Match[str]") -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def _unsaid(match: "re.Match[str]") -> str:
    """A comment gone, and a string without its words."""

    if match.group(1):
        return '"' + re.sub(r"[^\n]", "x", match.group(0)[1:-1]) + '"'
    return _blank(match)


def _without_macros(text: str) -> Tuple[str, List[int]]:
    """The text without macros that stand alone as a statement, which the
    grammar would join to the next line, and the lines they were on."""

    lines, gone, last = text.split("\n"), [], ";"
    for at, line in enumerate(lines):
        said = line.strip()
        if not said:
            continue
        if last[-1] in ";{}" and _ALONE.match(line):
            after = next((x.strip() for x in lines[at + 1 :] if x.strip()), "}")
            if after[0] not in "{;(.,?:=+-*/<>&|)":
                lines[at] = " " * len(line)
                gone.append(at + 1)
                continue
        # A line of the preprocessor ends what stands before it, whole or not.
        last = ";" if said[0] == "#" and said[-1] != "\\" else said
    return "\n".join(lines), gone


@dataclass(frozen=True)
class Param:
    name: str
    #: How it is written, without its name: ``const float *``.
    type: str
    pointer: bool
    reference: bool
    array: bool
    #: The memory its type names, where the language has it say so.
    memory: Optional[str]
    optional: bool = False

    @property
    def const(self) -> bool:
        return bool(re.search(r"\bconst\b", self.type))


class Word:
    """A name in a macro's text, as if it stood where the macro is used."""

    type = "identifier"
    named_children: Tuple[Any, ...] = ()
    children: Tuple[Any, ...] = ()

    def __init__(self, start: int, end: int, used: Any):
        self.start_byte, self.end_byte = start, end
        self.start_point, self.next_sibling = used.start_point, None
        self.id = -start - 1

    def child_by_field_name(self, _: str) -> None:
        return None


@dataclass(eq=False)
class Fn:
    """One function with its body."""

    name: str
    owner: str
    unit: "Unit"
    start: int
    end: int
    params: List[Param]
    body: Any
    #: Functions it is given as template arguments, with what each may take.
    given: Dict[str, List[Param]]
    variadic: bool = False
    #: What a constructor sets before its body: ``: seqlen(params.lens[b])``.
    sets: Any = None
    #: Its own template's parameters, in order: ``load<float, 4>`` gives them.
    asks: Tuple[str, ...] = ()

    @property
    def path(self) -> str:
        return self.unit.path

    @property
    def on_chip(self) -> bool:
        """Whether it is written to run on the GPU, whoever calls it."""

        if self.unit.language == "metal":
            return self.path.endswith(".metal") or any(p.memory for p in self.params)
        lines = self.unit.text.decode().split("\n")
        head = "\n".join(lines[self.start - 1 : self.body.start_point[0] + 1])
        return bool(re.search(r"\b__(?:device|global)__\b|_DEVICE\b", head))

    def takes(self, count: int) -> bool:
        need = sum(not p.optional for p in self.params)
        return need <= count and (self.variadic or count <= len(self.params))


@dataclass
class Unit:
    """One file, read as one of the two languages."""

    path: str
    language: str
    text: bytes = b""
    #: The same without the words the grammar does not know.
    bare: str = ""
    root: Any = None
    functions: List[Fn] = field(default_factory=list)
    #: Of each struct, its fields by name: how each is declared.
    fields: Dict[str, Dict[str, Param]] = field(default_factory=dict)
    #: The structs a struct is made from.
    bases: Dict[str, List[str]] = field(default_factory=dict)
    #: Types that stand for another: ``using TensorT = ...``.
    aliases: Dict[str, str] = field(default_factory=dict)
    #: What is declared outside any function.
    outside: Dict[str, Param] = field(default_factory=dict)
    #: Lines left out because only a macro stood there.
    left_out: List[int] = field(default_factory=list)
    _at: List[int] = field(default_factory=list)
    _named: List[str] = field(default_factory=list)

    def said(self, start: int, end: int) -> Optional[str]:
        """The memory named between two places of the file, or in the blanks
        before them: that is where its word stood."""

        start = self._back(start)
        at = bisect_left(self._at, start)
        return self._named[at] if at < len(self._at) and self._at[at] < end else None

    def listed(self, macro: str, node: Any) -> List["Word"]:
        """The names a macro stands for, ``#define ARGS x, y, n``, by its last
        definition above a place in the file."""

        before = self.text[: node.start_byte]
        defined = list(
            re.finditer(
                rb"^[ \t]*#[ \t]*define[ \t]+%s[ \t]+(\w+(?:[ \t]*,[ \t]*\w+)+)[ \t]*$"
                % re.escape(macro.encode()),
                before,
                re.M,
            )
        )
        if not defined:
            return []
        said = defined[-1]
        return [
            Word(said.start(1) + one.start(), said.start(1) + one.end(), node)
            for one in re.finditer(rb"\w+", said.group(1))
        ]

    def _back(self, start: int) -> int:
        while start and self.bare[start - 1].isspace():
            start -= 1
        return start

    def words(self, node: Any) -> str:
        return self.text[node.start_byte : node.end_byte].decode("utf-8", "replace")


def _errors(root: Any) -> int:
    count, queue = 0, [root]
    while queue:
        node = queue.pop()
        if node.type == "ERROR" or node.is_missing:
            count += 1
        elif node.has_error:
            queue.extend(node.children)
    return count


def _whole_ways(text: str) -> Tuple[str, List[int]]:
    """The text with one way of each ``#if`` whose ways hold half a statement,
    such as a loop's head with its ``{``, and the lines of the other ways."""

    lines, gone, open_ = text.split("\n"), [], []  # type: ignore[var-annotated]
    for at, line in enumerate(lines):
        word = re.match(r"\s*#\s*(if|else|elif|endif)", line)
        if word is None:
            continue
        if word.group(1) == "if":
            open_.append([at])
        elif open_:
            open_[-1].append(at)
        if word.group(1) != "endif" or not open_:
            continue
        marks = open_.pop()
        ways = [
            "\n".join(lines[one + 1 : two])
            for one, two in zip(marks, marks[1:], strict=False)
        ]
        if all(way.count("{") == way.count("}") for way in ways) and not any(
            re.search(r"\belse\s*$|^\s*else\b", way) for way in ways
        ):
            continue
        for here in marks:
            lines[here] = " " * len(lines[here])
        for here in range(marks[1] + 1, marks[-1]):
            if lines[here].strip():
                gone.append(here + 1)
            lines[here] = " " * len(lines[here])
    return "\n".join(lines), gone


def _one_way(text: str) -> str:
    """The text with the first way of each ``#if`` only, its other lines blank:
    for a file whose ways each hold half a statement."""

    out, open_ = [], []  # type: ignore[var-annotated]
    for line in text.split("\n"):
        word = re.match(r"\s*#\s*(ifdef|ifndef|if|elif|else|endif)\b", line)
        if word:
            if word.group(1).startswith("if"):
                open_.append(True)
            elif word.group(1) == "endif":
                open_ and open_.pop()
            elif open_:
                open_[-1] = False
            out.append(" " * len(line))
        else:
            out.append(line if all(open_) else re.sub(r"[^\n]", " ", line))
    return "\n".join(out)


def read(
    path: str,
    text: str,
    language: str,
    parser: Any,
    heads: Callable[[str], Optional[str]],
) -> Unit:
    """A file's functions, structs and outer variables. ``heads`` gives the
    head a macro writes: ``KERNEL(run, bool B)`` as ``void run(float *x)``."""

    # One byte to a character, so that places in both are the same.
    text = text.encode("ascii", "replace").decode("ascii")
    names = _NAMES[language]
    bare = _ATTRIBUTE.sub(_blank, _COMMENT.sub(_unsaid, text))
    unit = Unit(path, language)
    for word in re.finditer(rf"\b(?:{'|'.join(names)})\b", bare):
        unit._at.append(word.start())
        unit._named.append(names[word.group(0)])
    bare = _PLAIN.sub(_blank, bare)
    if language == "metal":
        bare = _METAL.sub(_blank, bare)
    bare = _LOOP_MACRO.sub(lambda m: "for".ljust(len(m.group(0))), bare)
    bare, unit.left_out = _without_macros(bare)
    bare, other_ways = _whole_ways(bare)
    unit.left_out += other_ways
    tree = parser.parse(bare.encode())
    if tree.root_node.type == "ERROR":
        other = parser.parse(_one_way(bare).encode())
        tree = other if _errors(other.root_node) < _errors(tree.root_node) else tree
    unit.text, unit.bare, unit.root = text.encode(), bare, tree.root_node
    _collect(unit, unit.root, "", [], heads, parser)
    return unit


def _collect(
    unit: Unit,
    node: Any,
    owner: str,
    given: List[Any],
    heads: Callable[[str], Optional[str]],
    parser: Any,
) -> None:
    for child in node.named_children:
        kind = child.type
        if kind == "function_definition":
            _function(unit, child, owner, given, heads, parser)
        elif kind == "template_declaration":
            _collect(unit, child, owner, [*given, child], heads, parser)
        elif kind in ("struct_specifier", "class_specifier", "union_specifier"):
            name = child.child_by_field_name("name")
            body = child.child_by_field_name("body")
            if name is None or body is None:
                continue
            called = re.match(r"\w*", unit.words(name)).group(0)  # type: ignore
            _collect(unit, body, called, given, heads, parser)
            _fields(unit, body, called)
            bases = next(
                (c for c in child.children if c.type == "base_class_clause"), None
            )
            if bases is not None:
                told = re.sub(r"<[^{}]*>", "", unit.words(bases))
                unit.bases[called] = re.findall(r"\w+", told)
        elif kind == "alias_declaration":
            name = child.child_by_field_name("name")
            what = child.child_by_field_name("type")
            inner = _struct(what.child_by_field_name("type") if what else None)
            if name is not None and inner is not None:
                _fields(unit, inner, unit.words(name))  # ``using V = union {…}``
            elif name is not None and what is not None:
                unit.aliases[unit.words(name)] = unit.words(what)
        elif kind == "type_definition":
            _collect(unit, child, owner, given, heads, parser)
            what = child.child_by_field_name("type")
            inner = _struct(what)
            name = child.child_by_field_name("declarator")
            if name is not None and inner is not None:
                _fields(unit, inner, unit.words(name))
            elif name is not None and what is not None and name.type.endswith("ier"):
                unit.aliases.setdefault(unit.words(name), unit.words(what))
        elif kind == "declaration" and not owner:
            for param in declared(unit, child):
                unit.outside.setdefault(param.name, param)
        elif kind in (
            *("namespace_definition", "declaration_list", "linkage_specification"),
            *("preproc_if", "preproc_ifdef", "preproc_else", "preproc_elif", "ERROR"),
            # A namespace the grammar lost its way in.
            *("field_declaration_list", "compound_statement"),
        ):
            _collect(unit, child, owner, given, heads, parser)


def _fields(unit: Unit, body: Any, called: str) -> None:
    mine = unit.fields.setdefault(called, {})
    for item in _inside(body, "field_declaration"):
        # A union without a name of its own, inside it.
        inner = _struct(item.child_by_field_name("type"))
        own = f"{called}__{item.start_byte}"
        if inner is not None:
            _fields(unit, inner, own)
        for param in declared(unit, item):
            mine[param.name] = replace(param, type=own) if inner else param


def _struct(node: Any) -> Any:
    """The fields a type lists where it is used."""

    if node is None or node.type not in (
        *("struct_specifier", "union_specifier", "class_specifier"),
    ):
        return None
    return node.child_by_field_name("body")


def _inside(node: Any, kind: str) -> Iterator[Any]:
    for child in node.named_children:
        if child.type == kind:
            yield child
        elif child.type.startswith("preproc_"):
            yield from _inside(child, kind)


def _function(
    unit: Unit,
    node: Any,
    owner: str,
    given: List[Any],
    heads: Callable[[str], Optional[str]],
    parser: Any,
) -> None:
    body = node.child_by_field_name("body")
    declarator = node.child_by_field_name("declarator")
    while declarator is not None and declarator.type != "function_declarator":
        inner = declarator.child_by_field_name("declarator")
        declarator = inner or next(iter(declarator.named_children), None)
    if body is None or declarator is None:
        return
    name = _last_name(unit.words(declarator.child_by_field_name("declarator")))
    scope = re.search(
        r"(\w+)\s*(?:<[^()]*>)?\s*::\s*~?\w+\s*$", _head(unit, declarator)
    )
    params, variadic = _params(unit, declarator.child_by_field_name("parameters"))
    first = given[-1] if given else node
    head = heads(unit.text[first.start_byte : body.start_byte].decode())
    if head:
        # The macro says what the kernel takes: read that instead.
        made = read(unit.path, head + "{}", unit.language, parser, lambda _: None)
        if not made.functions:
            return
        name, params = made.functions[0].name, made.functions[0].params
        variadic = made.functions[0].variadic
    if not name:
        return
    takes: Dict[str, List[Param]] = {}
    for template in given:
        listed = template.child_by_field_name("parameters")
        for item in listed.named_children if listed is not None else ():
            inner = item.child_by_field_name("declarator")
            if inner is not None and inner.type == "function_declarator":
                called = _last_name(unit.words(inner.child_by_field_name("declarator")))
                takes[called] = _params(unit, inner.child_by_field_name("parameters"))[
                    0
                ]
    asks = []
    listed = first.child_by_field_name("parameters") if given else None
    for item in listed.named_children if listed is not None else ():
        if item.type.startswith("variadic"):
            break
        words = [c for c in item.named_children if c.type.endswith("identifier")]
        asks.append(unit.words(words[-1]) if words else "")
    unit.functions.append(
        Fn(
            name,
            scope.group(1) if scope else owner,
            unit,
            first.start_point[0] + 1,
            node.end_point[0] + 1,
            params,
            body,
            takes,
            variadic,
            next(
                (c for c in node.children if c.type == "field_initializer_list"), None
            ),
            tuple(asks),
        )
    )


def _head(unit: Unit, declarator: Any) -> str:
    return unit.words(declarator).partition("(")[0]


def _last_name(text: str) -> str:
    names = re.findall(r"operator\s*\S+|\w+", re.sub(r"<[^<>]*>", "", text))
    return names[-1] if names else ""


def _params(unit: Unit, listed: Any) -> Tuple[List[Param], bool]:
    found, variadic = [], False
    for item in listed.children if listed is not None else ():
        if item.type in ("parameter_declaration", "optional_parameter_declaration"):
            if unit.words(item).strip() == "void":
                continue
            found += list(declared(unit, item)) or [_unnamed(unit, item)]
        elif item.type == "variadic_parameter_declaration" or item.type == "...":
            variadic = True
    return found, variadic


def _unnamed(unit: Unit, item: Any) -> Param:
    text = unit.words(item)
    return Param(
        "",
        text,
        "*" in text,
        "&" in text,
        False,
        unit.said(item.start_byte, item.end_byte),
        item.type.startswith("optional"),
    )


def declared(unit: Unit, node: Any) -> Iterator[Param]:
    """What a declaration, a parameter or a field declares."""

    items = [
        child
        for at, child in enumerate(node.children)
        if node.field_name_for_child(at) == "declarator"
    ]
    for item in items:
        yield declarator_of(unit, node, item)


def declarator_of(unit: Unit, node: Any, item: Any) -> Param:
    """How one name of a declaration is declared."""

    first = next(
        child
        for at, child in enumerate(node.children)
        if node.field_name_for_child(at) == "declarator"
    )
    pointer = reference = array = False
    while item.type not in ("identifier", "field_identifier", "type_identifier"):
        # ``abstract_…`` where it has no name, as in ``void (*act)(T *)``.
        if item.type.endswith("pointer_declarator"):
            # ``T (*rows)[2]`` points to arrays, ``T *rows[2]`` holds pointers.
            pointer, array = True, False
        reference = reference or item.type.endswith("reference_declarator")
        array = array or item.type.endswith("array_declarator")
        inner = item.child_by_field_name("declarator")
        inner = inner or next(
            (
                c
                for c in item.named_children
                if "declarator" in c.type or c.type.endswith("identifier")
            ),
            None,
        )
        if inner is None:
            break
        item = inner
    kind = unit.words(node)[: first.start_byte - node.start_byte].strip()
    return Param(
        unit.words(item).strip() if item.type.endswith("identifier") else "",
        kind + (" *" if pointer else "") + (" &" if reference else ""),
        pointer,
        reference,
        array,
        # ``device T * p``, and ``T device * p``.
        unit.said(node.start_byte, item.start_byte),
        node.type.startswith("optional"),
    )
