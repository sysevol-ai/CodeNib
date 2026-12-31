# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""How data moves in the kernels of a change: which memory each line touches.

A kernel is fast or slow by how often it goes to the memory far from the unit
that computes. This follows what a kernel is given, its buffers, through the
variables, accessors and functions the source hands them to, and says of each
line whether it reads or writes far memory, memory a group of threads shares,
or a constant table. Where the source reads an element of far memory it has
read before, or reads back one it wrote, it says so and names the other line.

It reads source and runs nothing. It says which memory an address is in, not
which cache answers, how long that takes or what holds the kernel up; only a
measurement can. A line it cannot follow is left out and counted as unread.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import zip_longest
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    FrozenSet,
    Iterable,
    Iterator,
    List,
    Mapping,
    Optional,
    Set,
    Tuple,
)

from .kernel_source import (
    CONSTANT,
    FAR,
    NEAR,
    OWN,
    WORDS,
    Fn,
    Param,
    Unit,
    _last_name,
    declarator_of,
    declared,
    read,
)
from .kernels import _DEFINE, _KERNEL, SOURCES, _Source, kernels
from .reach import MAX_CHANGED, Uses, changed_lines

#: Seconds for one change, functions followed into each other, and what is
#: noted of one kernel before it counts as too large.
MAX_SECONDS = 12.0
MAX_DEPTH = 14
MAX_EVENTS = 20_000
#: Functions of one name that a call may mean.
MAX_WAYS = 32
#: Lines listed of one function.
MAX_LISTED = 400

#: Libraries whose functions are known by name below, and not read.
_LIBRARIES = re.compile(r"(^|/)(cute|cutlass|cub|thrust|c10|ATen|torch)/")

#: Accessor methods and functions that give another view of the same memory.
_VIEWS = {
    *("data", "get", "partition_S", "partition_D", "partition_A", "partition_B"),
    *("partition_C", "retile_S", "retile_D", "retile", "local_tile", "local_partition"),
    *("logical_divide", "logical_product", "zipped_divide", "tiled_divide", "recast"),
    *("flat_divide", "group_modes", "flatten", "coalesce", "group", "filter_zeros"),
    *("raw_pointer_cast", "begin", "addressof", "dice", "slice", "select", "unwrap"),
    *("static_pointer_cast", "launder", "assume_aligned", "recast_ptr", "composition"),
    "__cvta_generic_to_shared",
}
#: What puts a pointer into one memory, whatever it was before.
_INTO = {
    "make_gmem_ptr": FAR,
    "make_smem_ptr": NEAR,
    "make_cmem_ptr": CONSTANT,
    "make_rmem_ptr": OWN,
}
#: What makes storage of a thread's own.
_MAKES = {
    *("make_fragment_like", "partition_fragment_A", "partition_fragment_B"),
    *("partition_fragment_C", "make_identity_tensor"),
}
#: Reads and writes known by name: which argument is read, which is written.
_KNOWN: Dict[str, Tuple[Tuple[int, ...], Tuple[int, ...]]] = {
    "__ldg": ((0,), ()),
    "memcpy": ((1,), (0,)),
    "memmove": ((1,), (0,)),
    "memset": ((), (0,)),
    "clear": ((), (0,)),
    "atomic_load_explicit": ((0,), ()),
    "atomic_store_explicit": ((), (0,)),
    "simdgroup_load": ((1,), ()),
    "simdgroup_store": ((), (1,)),
}
_ATOMIC = re.compile(
    r"atomic(Add|Sub|Exch|Min|Max|Inc|Dec|CAS|And|Or|Xor"
    r"|_(fetch|exchange|compare)_\w+)$"
)
#: Metal's textures: the language keeps them all in device memory. What each
#: does with one of its elements, and what only asks about it.
_TEXTURE = re.compile(r"(?:texture|depth)(?:[123]d|cube|_buffer)\w*$")
_TEXELS = {
    **dict.fromkeys(("read", "sample", "sample_compare", "sample_min_max"), ("in",)),
    **dict.fromkeys(("gather", "gather_compare", "atomic_load"), ("in",)),
    **dict.fromkeys(("write", "atomic_store"), ("out",)),
}
#: CUDA's, asked for by a handle that does not say what is behind it.
_FETCH = re.compile(r"(?:tex|surf)(?:[123]D|Cubemap)\w*$")
#: Where threads wait for each other: no compiler keeps a value across it.
_WAITS = {
    *("threadgroup_barrier", "simdgroup_barrier", "__syncthreads", "sync"),
    *("mem_fence", "__threadfence", "__threadfence_block"),
}
#: Asks about a value and touches nothing.
_ASKS = {
    *("sizeof", "alignof", "decltype", "size", "rank", "shape", "layout", "stride"),
    *("static_assert", "CUTE_STATIC_ASSERT_V", "CUTE_STATIC_ASSERT", "assert"),
    *("GGML_UNUSED", "UNUSED", "extent", "remove_extent"),
}
#: Instructions, written out, that go to memory.
_ASM_MEMORY = re.compile(
    r"\b(?:ld|st|atom|red|tex|sust|suld|ldu)\.|\bcp\.async\.(?!wait|commit)|\["
)
#: What may go to memory, by the grammar's names, and what never does.
_ACCESSES = {
    *("subscript_expression", "pointer_expression", "field_expression"),
    *("call_expression", "gnu_asm_expression", "ERROR"),
}
_TYPES = {
    *("template_argument_list", "type_descriptor", "static_assert_declaration"),
    *("sizeof_expression", "alignof_expression", "decltype", "alias_declaration"),
    *("type_definition", "preproc_call", "preproc_def", "preproc_function_def"),
}
#: A number that may be an address.
_ADDRESS = re.compile(r"(?:u?int(?:ptr|64)_t|size_t|u?long|void)?")
_YES, _NO = ("text", "true"), ("text", "false")
#: What a template can be given that is known by its name alone: no two of these
#: types are one.
_PLAIN = {
    *("true", "false"),
    *("half", "half2", "float", "float2", "float4", "double", "void", "int", "char"),
    *("nv_bfloat16", "nv_bfloat162", "__nv_bfloat16", "__nv_bfloat162"),
}
_SAME = re.compile(r"(?:std::)?is_same(?:_v)?\s*<\s*(\w+)\s*,\s*(\w+)\s*>(?:::value)?")
#: What a line has to say to go to memory: ``a[i]``, ``p->x``, ``*p``, ``f(p)``.
_MAY = re.compile(
    r"\[|->|(?:^|[=(,;+])\s*\*\s*\w"
    r"|\b(?!(?:for|if|while|switch|return|constexpr|sizeof|static_assert)\b)\w+\s*\("
)
#: What reads an address or takes one, in the text of a macro.
_GOES = re.compile(r"\[|->|(?:^|[^\w)\s&])\s*(?:\*|&(?!&))\s*\w")
_GIVEN = "template_argument_list"
_CASTS = {"static_cast", "reinterpret_cast", "const_cast", "bit_cast"}
_SCALAR = re.compile(
    r"^(?:(?:const|constexpr|static|volatile|unsigned|signed|register|mutable|inline"
    r"|typename|std::)\s*)*(?:bool|char|short|int|long|float|double|half|uint|ushort"
    r"|uchar|size_t|ptrdiff_t|bfloat|index_t|dim3|u?int(?:8|16|32|64)_t"
    r"|(?:float|half|u?int|u?short|u?char|bool|long|double|bfloat|packed_float)"
    r"[1-4](?:x[2-4])?)\b"
)
#: The parts of a small vector, as both languages name them.
_PART = re.compile(r"[xyzwrgba]{1,4}$|s[0-9a-fA-F]$")
_NOWHERE = {("text", "nullptr"), ("text", "NULL"), ("text", "0")}


@dataclass(frozen=True)
class Value:
    """What an expression stands for.

    ``kind`` is ``value`` (a number), ``place`` (an address or an accessor:
    reading through it touches memory), ``element`` (one thing in memory, not
    read yet), ``table`` (a thread's own array of addresses), ``object``,
    ``given`` (the struct a kernel is started with), ``lambda``, ``functions``
    (one of those that ``node`` names) or ``unknown``.
    ``key`` numbers what it is worth: two expressions of one key are worth the
    same.
    """

    key: int
    kind: str = "value"
    memory: FrozenSet[str] = frozenset()
    #: The kernel's buffers it points into, by the names the kernel has.
    buffers: FrozenSet[str] = frozenset()
    #: The class of an object; the way to a field of what a kernel is given.
    name: str = ""
    #: The struct a kernel is given; ``?`` for an object made of what is not
    #: known, and ``*`` for an address in a memory that is not.
    type: str = ""
    #: A lambda with its function; the names of functions; of an object, those
    #: that its fields hold.
    node: Any = None


@dataclass(frozen=True)
class Call:
    """A function on the way, with where it was called and on what."""

    fn: Fn
    path: str
    line: int
    #: How the caller writes each argument, and what it stands for.
    given: Tuple[Tuple[str, Value], ...] = ()


@dataclass(frozen=True, eq=False)
class Event:
    way: str  # "in": read, "out": written, "?": handed to code not followed
    value: Value
    line: int
    text: str
    loops: Tuple[int, ...]
    #: The conditions it runs under, by key.
    when: Tuple[int, ...]
    waits: int
    calls: Tuple[Call, ...]
    #: How many of the calls it is not known to happen in: those above one of
    #: several functions, any of which may be the one that is called.
    above: int = 0


@dataclass
class _Frame:
    """A function that waits for one it called, with its names."""

    fn: Fn
    scopes: List[Dict[str, Value]]
    this: Optional[Value]


class _Full(Exception):
    """Too much was noted, or it took too long."""


class Library:
    """The functions, structs and tables that one kernel's file can see."""

    def __init__(self, source: _Source, parser: Any):
        self.source = source
        self.parser = parser
        self._units: Dict[Tuple[str, str], Unit] = {}
        self._seen: Dict[Tuple[str, str], List[str]] = {}
        self._makers: Dict[str, Dict[str, Tuple[List[str], str]]] = {}
        self._macros: Dict[str, Dict[str, Tuple[List[str], str]]] = {}
        self._words: Dict[str, FrozenSet[str]] = {}
        self._sets: Dict[Tuple[str, str], FrozenSet[int]] = {}
        self._counts: Dict[Fn, bool] = {}
        self._named: Dict[Tuple[str, str, str], List[Fn]] = {}
        self._looked: Dict[Tuple[str, str, str, str], List[Any]] = {}

    def files(self, path: str) -> List[str]:
        key = (path, "")
        if key not in self._seen:
            self._seen[key] = sorted(
                p for p in self.source.reads(path) if not _LIBRARIES.search(p)
            )
        return self._seen[key]

    def language(self, path: str) -> str:
        """Metal or CUDA, by the file or by one that includes it."""

        if path.endswith(".metal"):
            return "metal"
        if path.endswith((".cu", ".cuh")):
            return "cuda"
        text = self.source.file(path).text
        if "__device__" in text or "__global__" in text:
            return "cuda"
        said = re.search(
            r"\b(?:device|threadgroup|thread)\s+(?:const\s+)?\w+\s*[*&]", text
        )
        return "metal" if said or "metal_stdlib" in text else "cuda"

    def unit(self, path: str, language: str) -> Unit:
        key = (path, language)
        if key not in self._units:
            text = self.source.file(path).text

            def heads(written: str) -> Optional[str]:
                return self._head(path, written)

            self._units[key] = read(path, text, language, self.parser, heads)
        return self._units[key]

    def _head(self, path: str, written: str) -> Optional[str]:
        """The function head a macro stands for, where it writes a kernel's."""

        said = re.match(r"\s*(\w+)\s*\((.*)\)\s*$", written, re.S)
        if said is None:
            return None
        if path not in self._makers:
            self._makers[path] = {
                name: ([a.strip() for a in given.split(",")], body)
                for file in self.files(path)
                for name, given, body in _DEFINE.findall(self.source.file(file).text)
                if re.search(_KERNEL, body)
            }
        made = self._makers[path].get(said.group(1))
        if made is None:
            return None
        names, body = made
        given = [a.strip() for a in said.group(2).split(",")]
        body = body.replace("\\\n", " ")
        for at, name in enumerate(names):
            if name == "...":
                body = body.replace("__VA_ARGS__", ", ".join(given[at:]) or "int _")
            elif at < len(given):
                body = re.sub(rf"\b{re.escape(name)}\b", given[at], body)
        # A word of the project's own between the types, such as a modifier.
        return re.sub(r"\b[A-Z][A-Z0-9_]{3,}\b(?!\s*\()", " ", body)

    def _has(self, path: str, name: str) -> bool:
        """Whether a file has a word at all, to read no more files than needed."""

        if path not in self._words:
            text = self.source.file(path).text
            self._words[path] = frozenset(re.findall(r"\w+", text))
        return re.match(r"\w*", name).group(0) in self._words[path]  # type: ignore

    def named(self, name: str, path: str, language: str) -> List[Fn]:
        """The functions of a name that a file can see."""

        key = (name, path, language)
        if key not in self._named:
            self._named[key] = [
                fn
                for file in self.files(path)
                if self._has(file, name)
                for fn in self.unit(file, language).functions
                if fn.name == name
            ]
        return self._named[key]

    def look(self, what: str, name: str, path: str, language: str) -> List[Any]:
        """The ``fields``, ``aliases`` or ``outside`` of a name; ``field``
        gives how each struct that has a field of the name declares it."""

        key = (what, name, path, language)
        if key not in self._looked:
            units = [
                self.unit(file, language)
                for file in self.files(path)
                if self._has(file, name)
            ]
            self._looked[key] = (
                [
                    fields[name]
                    for unit in units
                    for fields in unit.fields.values()
                    if name in fields
                ]
                if what == "field"
                else [
                    getattr(unit, what)[name]
                    for unit in units
                    if name in getattr(unit, what)
                ]
            )
        return self._looked[key]

    def macro(self, name: str, path: str) -> Optional[Tuple[List[str], str]]:
        """What a macro with arguments that a file can see takes and stands for."""

        if path not in self._macros:
            self._macros[path] = {
                called: ([one.strip() for one in given.split(",")], body)
                for file in self.files(path)
                for called, given, body in _DEFINE.findall(self.source.file(file).text)
            }
        return self._macros[path].get(name)

    def sets(self, name: str, path: str) -> FrozenSet[int]:
        """Which of its arguments a macro gives a new value, by their order."""

        if (name, path) not in self._sets:
            names, body = self.macro(name, path) or ([], "")
            self._sets[name, path] = frozenset(
                at
                for at, word in enumerate(names)
                if re.search(rf"\b{re.escape(word)}\b\s*\)?\s*[-+*/|&^]?=(?!=)", body)
            )
        return self._sets[name, path]

    def counts(self, fn: Fn, path: str) -> bool:
        """Whether a function only counts with the numbers it is given, as one
        that chooses a tile size does: neither it nor what it calls can go to
        memory, or give an address or a function back."""

        if fn not in self._counts:
            seen, queue = {fn}, [fn]
            only = True
            while queue and only:
                calls = self._counted(queue.pop(), path)
                only = calls is not None and self._counts.get(fn, True)
                more = set(calls or ()) - seen
                seen |= more
                queue.extend(more)
            self._counts.update(dict.fromkeys(seen if only else [fn], only))
        return self._counts[fn]

    def _counted(self, fn: Fn, path: str) -> Optional[Set[Fn]]:
        """The functions one calls, if it goes to no memory itself."""

        words, language = fn.unit.words, fn.unit.language
        parts = [part for part in (fn.sets, fn.body) if part is not None]
        if (
            any(
                p.pointer or p.array or p.memory or (p.reference and not p.const)
                for p in fn.params
            )
            or any(_accesses(fn))
            or any(_find(fn.body, "lambda_expression"))
        ):
            return None
        called: Set[str] = set()
        for call in _find(fn.body, "call_expression"):
            name = _last_name(words(call.named_children[0]))
            given = call.named_children[-1].named_children
            if self.named(name, path, language) or _asks(name):
                called.add(name)
            elif self.macro(name, path):
                called.add(name)
                queue, seen = [name], {name}
                while queue:  # what it stands for, and the macros in that
                    body = (self.macro(queue.pop(), path) or ([], ""))[1]
                    if _GOES.search(body):
                        return None
                    more = set(re.findall(r"(\w+)\s*(?:<[^<>]*>\s*)?\(", body)) - seen
                    seen |= more
                    for one in more:
                        if self.named(one, path, language):
                            called.add(one)
                        elif self.macro(one, path):
                            queue.append(one)
                        elif not _asks(one) and one not in ("if", "return", "switch"):
                            return None
            elif not all(one.type.endswith("literal") for one in given):
                return None
        for name in {words(one) for part in parts for one in _find(part, "identifier")}:
            if name in _WAITS or name in fn.unit.outside:
                return None
            if name not in called and self.named(name, path, language):
                return None  # the function itself, not what it gives
        return {one for name in called for one in self.named(name, path, language)}

    def at(self, path: str, line: int, language: str) -> Optional[Fn]:
        around = [
            fn
            for fn in self.unit(path, language).functions
            if fn.start <= line <= fn.end
        ]
        return min(around, key=lambda fn: fn.end - fn.start, default=None)


class Reader:
    """Follows one kernel from its arguments through the calls it makes."""

    def __init__(
        self,
        library: Library,
        kernel: Fn,
        language: str,
        until: float,
        told: Iterable[Fn] = (),
    ):
        self.library = library
        self.kernel = kernel
        self.language = language
        self.until = until
        self.events: List[Event] = []
        #: Functions to tell of, and the lines of each that went to a thread's
        #: own memory: for another caller the same line may go further.
        self.told = frozenset(told)
        self.nearby: Dict[Fn, Set[Tuple[int, str, str]]] = {}
        #: What each key is made of, and the key of each such thing.
        self.made: List[Tuple[Any, ...]] = [()]
        self._keys: Dict[Tuple[Any, ...], int] = {}
        #: Of each loop, what it runs over.
        self.over: Dict[int, int] = {}
        self.scopes: List[Dict[str, Value]] = []
        self.loops: Tuple[int, ...] = ()
        self.when: Tuple[int, ...] = ()
        self.calls: Tuple[Call, ...] = ()
        self.waits = 0
        self.writes = 0
        self.returned: List[Value] = []
        self.frames: List[_Frame] = []
        self.above = 0
        self.fn = kernel
        #: What a method was called on, where that is in memory.
        self.this: Optional[Value] = None
        self.whole = True
        #: The functions gone into, and the expressions gone through in them.
        self.entered: Set[Fn] = {kernel}
        self.heard: Set[Tuple[Fn, int, int]] = set()

    # ---------- keys ----------

    def key(self, *made: Any) -> int:
        if made not in self._keys:
            self._keys[made] = len(self.made)
            self.made.append(made)
        return self._keys[made]

    def new(self) -> int:
        """A key nothing else has: what it stands for is not known."""

        return self.key("new", len(self.made))

    def since(self) -> str:
        """Marks a value read from memory: after a write it may be another."""

        return f"@{self.writes}"

    def same(self, one: int, two: int, shared: FrozenSet[int]) -> bool:
        """Whether two keys walk the same elements: a loop both are in counts
        as itself, and any other by what it runs over."""

        if one == two:
            return True
        a, b = self.made[one], self.made[two]
        if len(a) != len(b) or a[0] != b[0]:
            return False
        if a[0] == "loop":
            if a[1] in shared or b[1] in shared:
                return False
            return self.same(self.over[a[1]], self.over[b[1]], shared)
        if a[0] in ("new", "text", "turn"):
            return False
        return all(
            (
                self.same(x, y, shared)
                if isinstance(x, int) and isinstance(y, int)
                else x == y
            )
            for x, y in zip(a[1:], b[1:], strict=False)
        )

    def made_from(self, key: int, part: int) -> bool:
        """Whether one key was built with another."""

        queue, seen = [key], set()
        while queue:
            here = queue.pop()
            if here == part:
                return True
            if here < part or here in seen:
                continue  # what a key is made of was there before it
            seen.add(here)
            if self.made[here][0] not in ("new", "turn", "loop", "text"):
                queue += [one for one in self.made[here][1:] if isinstance(one, int)]
        return False

    # ---------- the kernel ----------

    def run(self) -> None:
        values = {}
        for param in self.kernel.params:
            values[param.name] = self._start(param)
        self.scopes = [values]
        self.calls = (Call(self.kernel, self.kernel.path, self.kernel.start),)
        try:
            self.block(self.kernel.body)
        except (_Full, RecursionError):
            self.whole = False

    def _start(self, param: Param) -> Value:
        """What a kernel's parameter is when it is started."""

        key = self.key("text", param.name)
        names = frozenset((param.name,))
        if param.pointer or (param.array and self.language == "metal"):
            memory = param.memory or (FAR if self.language == "cuda" else "")
            if memory:
                kind = _class(param.type)
                return Value(key, "place", frozenset((memory,)), names, kind)
            return Value(key, "unknown")
        if self.language == "metal" and _TEXTURE.match(_class(param.type)):
            return Value(key, "place", frozenset((FAR,)), names, _class(param.type))
        if self.language == "metal" and _holds_textures(param.type):
            return Value(key, "unknown", type="*")
        if param.memory in (FAR, NEAR) and param.reference:
            return Value(key, "element", frozenset((param.memory,)), names)
        if _SCALAR.match(param.type):
            return Value(key)
        return Value(key, "given", name=param.name, type=_class(param.type))

    def unbound(self) -> None:
        """Reads a function no kernel was seen to call: its pointers are known
        only as far as it names their memory itself."""

        self.scopes = [
            {
                param.name: (self._start(param) if param.memory else self._blind(param))
                for param in self.kernel.params
            }
        ]
        self.calls = (Call(self.kernel, self.kernel.path, self.kernel.start),)
        try:
            self.block(self.kernel.body)
        except (_Full, RecursionError):
            self.whole = False

    def _blind(self, param: Param) -> Value:
        if self.language == "metal" and _TEXTURE.match(_class(param.type)):
            return self._start(param)
        key = self.key("text", param.name)
        if param.pointer or param.array:
            return Value(key, "unknown", type="*")
        return Value(key) if _SCALAR.match(param.type) else Value(key, "unknown")

    # ---------- what is noted ----------

    def words(self, node: Any) -> str:
        return self.fn.unit.words(node)

    def note(self, way: str, value: Value, node: Any) -> None:
        if value.memory == {OWN}:
            event = None
            for depth in range(max(1, self.above), len(self.calls)):
                fn = self.calls[depth].fn
                if fn in self.told:
                    event = event or self._event(way, value, node)
                    key = _line(event, depth), way, _what(self, event, depth)
                    self.nearby.setdefault(fn, set()).add(key)
        elif value.memory:
            if len(self.events) >= MAX_EVENTS or time.monotonic() > self.until:
                raise _Full
            self.events.append(self._event(way, value, node))
        self.writes += way != "in"

    def _event(self, way: str, value: Value, node: Any) -> Event:
        return Event(
            way,
            value,
            node.start_point[0] + 1,
            " ".join(self.words(node).split()),
            self.loops,
            self.when,
            self.waits,
            self.calls,
            self.above,
        )

    def lost(self, node: Any, value: Optional[Value] = None) -> None:
        """Something reached memory in a way this does not follow."""

        if value is not None and value.memory == {OWN}:
            return
        self.events.append(self._event("?", value or Value(0, "unknown"), node))

    # ---------- names ----------

    def find(self, name: str) -> Optional[Value]:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None

    def put(self, name: str, value: Value) -> None:
        for scope in reversed(self.scopes):
            if name in scope:
                scope[name] = value
                return
        self.scopes[-1][name] = value

    def look(self, what: str, name: str) -> List[Any]:
        """Of what a file outside a function says of a name."""

        path = self.kernel.path
        found = self.library.look(what, name, path, self.language)
        if self.fn.path != path and not found:
            found = self.library.look(what, name, self.fn.path, self.language)
        return found

    def _name(self, name: str, node: Any) -> Value:
        value = self.find(name)
        if value is not None:
            return value
        owner = self.fn.owner
        if owner:
            for fields in self.look("fields", owner):
                if name in fields and self.this is not None:
                    key = self.key("field", self.this.key, name)
                    return self._within(self.this, key, name)
                if name in fields:
                    return self._field_of(fields[name], ("text", f"{owner}.{name}"))
        for param in self.look("outside", name)[:1]:
            memory = param.memory
            if memory in (FAR, NEAR, CONSTANT):
                kind = "place" if param.array or param.pointer else "element"
                if kind == "element" and (memory == CONSTANT or param.const):
                    break  # a constant of the compiler's, not a table
                return Value(
                    self.key("text", name),
                    kind,
                    frozenset((memory,)),
                    frozenset((name,)),
                )
        if any(
            self.library.named(name, path, self.language)
            for path in dict.fromkeys((self.kernel.path, self.fn.path))
        ):
            key = self.key("text", name)
            return Value(key, "functions", node=frozenset((name,)))
        return Value(self.key("text", name))

    def _template_function(self, node: Any) -> Value:
        """``load<T, 4>``, not called: the function itself."""

        value = self._name(self.words(node.child_by_field_name("name")), node)
        text = " ".join(self.words(node).split())
        if value.kind == "functions":
            told = ",".join(self._types(node))
            names = frozenset(f"{name}<{told}" for name in value.node)
            value = replace(value, node=names)
        return replace(value, key=self.key("text", text))

    def _types(self, node: Any) -> Tuple[str, ...]:
        """What ``load<T, 4, true>`` gives the template: each type and each
        yes or no that is known here, and nothing for the others."""

        listed = next((c for c in node.children if c.type == _GIVEN), None)
        return tuple(
            self._plain(self.words(one))
            for one in (listed.named_children if listed is not None else ())
            if one.type != "comment"
        )

    def _plain(self, name: str) -> str:
        name = name.strip()
        kind, held = self.find(f"<{name}>"), self.find(name)
        if kind is not None:
            return kind.name
        sure = self.sure(held) if held is not None else None
        name = name if sure is None else str(sure).lower()
        return name if name in _PLAIN else ""

    def _same(self, node: Any) -> Optional[Value]:
        """``is_same_v<T, half>``, where it is known what ``T`` is."""

        said = _SAME.fullmatch(self.words(node).strip())
        one, two = (self._plain(said.group(at)) if said else "" for at in (1, 2))
        return self.told_as(one == two) if one and two else None

    def sure(self, value: Value) -> Optional[bool]:
        """Whether a condition always holds, or never does."""

        made = self.made[value.key]
        return made == _YES if made in (_YES, _NO) else None

    def told_as(self, sure: bool) -> Value:
        return Value(self.key(*(_YES if sure else _NO)))

    def _field_of(self, field_: Param, made: Tuple[Any, ...]) -> Value:
        """What a field of an object of the kernel's own is."""

        key = self.key(*made, self.since())
        if field_.pointer or field_.reference:
            return Value(key, "unknown")
        if field_.array:
            return Value(key, "place", frozenset((OWN,)), name=_class(field_.type))
        kind = field_.type
        for _ in range(3):
            told = re.sub(r"\b(?:const|typename|static|mutable)\b", "", kind).strip()
            if _SCALAR.match(told):
                return Value(key)
            other = self.look("aliases", told) if re.fullmatch(r"\w+", told) else []
            if not other:
                break
            kind = other[0]
        if re.search(r"\bmake_tensor\s*<", kind):
            return Value(key, "place", frozenset((OWN,)))
        return Value(key, "object", name=_class(kind))

    # ---------- statements ----------

    def block(self, node: Any) -> None:
        self.scopes.append({})
        try:
            for child in node.named_children:
                self.do(child)
        finally:
            self.scopes.pop()

    def do(self, node: Any) -> None:
        kind = node.type
        if kind == "compound_statement":
            self.block(node)
        elif kind == "declaration":
            self.declare(node)
        elif kind == "if_statement":
            self._if(node)
        elif kind in ("preproc_if", "preproc_ifdef", "preproc_elif", "preproc_else"):
            self._ways(node)
        elif kind == "for_statement":
            self._for(node)
        elif kind in ("while_statement", "do_statement", "for_range_loop"):
            self._while(node)
        elif kind == "switch_statement":
            self._switch(node)
        elif kind == "return_statement":
            for child in node.named_children:
                value = self.value(child)
                self.returned.append(value)
        elif kind in ("expression_statement", "else_clause", "labeled_statement"):
            for child in node.named_children:
                if kind == "expression_statement":
                    self.value(child)
                else:
                    self.do(child)
        elif kind == "ERROR":
            self.lost(node)
        elif kind in ("alias_declaration", "type_definition"):
            name = node.child_by_field_name("name") or node.child_by_field_name(
                "declarator"
            )
            what = self.words(node.child_by_field_name("type"))
            if name is not None:
                one = Value(self.new(), "object", name=self._kind(what))
                self.scopes[-1][f"type {self.words(name)}"] = one
        elif kind in (
            *("comment", "using_declaration"),
            *("static_assert_declaration", "break_statement", "continue_statement"),
            *(
                "preproc_def",
                "preproc_function_def",
                "preproc_call",
                "struct_specifier",
            ),
            *("statement_identifier", "goto_statement", "attributed_declarator"),
        ):
            return
        elif kind.endswith(("expression", "literal", "identifier")):
            self.value(node)
        else:
            for child in node.named_children:
                self.do(child)

    def under(self, condition: int, act: Callable[[], None]) -> Dict[int, Any]:
        """Runs one way of a branch, and gives what the names were after it."""

        before = [dict(scope) for scope in self.scopes]
        when, self.when = self.when, (*self.when, condition)
        try:
            act()
        finally:
            self.when = when
            after, self.scopes = self.scopes, before
        return after  # type: ignore[return-value]

    def join(self, ways: List[Any]) -> None:
        """What the names are after branches that each may have changed them."""

        for at, scope in enumerate(self.scopes):
            for name, value in list(scope.items()):
                all_ = {way[at].get(name, value) for way in ways}
                if len(all_) > 1:
                    scope[name] = self.either(list(all_), self.new())
        # What a branch declared for the lines after it, as ``#if`` can.
        for name in {n for way in ways for n in way[-1]} - self.scopes[-1].keys():
            some = {way[-1][name] for way in ways if name in way[-1]}
            self.scopes[-1][name] = (
                some.pop() if len(some) == 1 else self.either(list(some), self.new())
            )

    def either(self, values: List[Value], key: int) -> Value:
        """One of several values, told as far as all of them agree."""

        chosen = [value for value in values if value.node is not None]
        if chosen and all(
            (
                value.kind == chosen[0].kind
                if value.node is not None
                else self.made[value.key] in _NOWHERE
            )
            for value in values
        ):
            if chosen[0].kind == "functions":
                names = frozenset().union(*(value.node for value in chosen))
                return replace(chosen[0], key=key, node=names)
            if chosen[0].kind == "object" and len({v.name for v in chosen}) == 1:
                fields: Dict[str, List[Value]] = {}
                for value in chosen:
                    for name, held in value.node:
                        fields.setdefault(name, []).append(held)
                node = tuple((n, self.either(v, key)) for n, v in fields.items())
                return replace(chosen[0], key=key, node=node)
        if any(value.kind == "place" for value in values):
            # No address on one way is no other memory.
            values = [
                v
                for v in values
                if self.made[v.key] not in _NOWHERE
                and not (v.kind == "unknown" and v.name == "unset")
            ]
        kinds = {value.kind for value in values}
        if len(kinds) > 1 or kinds & {"unknown", "lambda", "object", "given", "table"}:
            if kinds == {"table"}:
                return replace(
                    values[0],
                    key=key,
                    memory=frozenset().union(*(v.memory for v in values)),
                    buffers=frozenset().union(*(v.buffers for v in values)),
                )
            if len(kinds) == 1 and len({(v.name, v.node) for v in values}) == 1:
                return replace(values[0], key=key)
            if kinds <= {"value", "object"}:
                return Value(key)
            return Value(key, "unknown")
        return Value(
            key,
            kinds.pop(),
            frozenset().union(*(value.memory for value in values)),
            frozenset().union(*(value.buffers for value in values)),
        )

    def _if(self, node: Any) -> None:
        condition = node.child_by_field_name("condition")
        self.scopes.append({})
        for child in condition.named_children if condition is not None else ():
            if child.type in ("init_statement", "declaration"):
                self.do(child)
        value = condition and condition.child_by_field_name("value")
        held = self.value(value) if value is not None else None
        asked = held.key if held is not None else self.new()
        then = node.child_by_field_name("consequence")
        other = node.child_by_field_name("alternative")
        sure = self.sure(held) if held is not None else None
        if sure is not None:
            if sure or other is not None:
                self.do(then if sure else other)
            self.scopes.pop()
            return
        ways = [self.under(self.key("is", asked), lambda: self.do(then))]
        no = self.key("not", asked)
        ways.append(self.under(no, lambda: other is not None and self.do(other)))
        self.join(ways)
        self.scopes.pop()
        if other is None and _jumps(then):
            # What follows runs only where this branch was not taken.
            self.when = (*self.when, no)

    def _ways(self, node: Any) -> None:
        """``#if``: one way or the other is compiled, never both."""

        name = node.child_by_field_name("name") or node.child_by_field_name("condition")
        other = node.child_by_field_name("alternative")
        text = self.words(name) if name is not None else str(node.start_byte)
        asked = self.key("text", f"#{text}")

        def act() -> None:
            for child in node.named_children:
                if child not in (name, other):
                    self.do(child)

        if node.type == "preproc_else":
            act()
            return
        ways = [self.under(self.key("is", asked), act)]
        no = self.key("not", asked)
        ways.append(self.under(no, lambda: other is not None and self.do(other)))
        self.join(ways)

    def _switch(self, node: Any) -> None:
        condition = node.child_by_field_name("condition")
        value = condition and condition.child_by_field_name("value")
        asked = self.value(value).key if value is not None else self.new()
        ways = []
        body = node.child_by_field_name("body")
        for case in body.named_children if body is not None else ():
            if case.type != "case_statement":
                continue
            on = case.child_by_field_name("value")
            text = self.words(on) if on is not None else "default"

            def act(case: Any = case, on: Any = on) -> None:
                for child in case.named_children:
                    if child != on:
                        self.do(child)

            ways.append(self.under(self.key("case", asked, text), act))
        if ways:
            self.join([*ways, [dict(scope) for scope in self.scopes]])

    def assigned(self, node: Any) -> Set[str]:
        """The names a loop gives another value to."""

        found: Set[str] = set()
        queue = [node]
        while queue:
            here = queue.pop()
            target = None
            if here.type == "assignment_expression":
                target = here.child_by_field_name("left")
            elif here.type == "update_expression":
                target = here.child_by_field_name("argument")
            # ``box.x = 1`` gives ``box`` another value; ``p[i] = 1`` leaves
            # ``p`` where it points.
            while target is not None and target.type in (
                *("field_expression", "call_expression", "parenthesized_expression"),
            ):
                target = target.named_children[0] if target.named_children else None
            if target is not None and target.type == "identifier":
                found.add(self.words(target))
            queue.extend(here.named_children)
        return found

    def _loop(self, node: Any, own: Set[str], act: Callable[[], None]) -> None:
        """Runs a loop's body once, as any of its turns: what an earlier turn
        may have changed is known only by the memory it is in."""

        loop = len(self.made)
        changed = self.assigned(node) - own
        for _ in range(4):
            before: Dict[str, Value] = {}
            for name in changed:
                value = self.find(name)
                if value is not None:
                    before[name] = replace(value, key=self.key("turn", loop, name))
                    self.put(name, before[name])
            entry = [dict(scope) for scope in self.scopes]
            events, returned = len(self.events), len(self.returned)
            waits, writes = self.waits, self.writes
            loops, self.loops = self.loops, (*self.loops, loop)
            when = self.when
            try:
                act()
            finally:
                self.loops, self.when = loops, when
            if any(_find(node, "break_statement")) or any(
                _find(node, "return_statement")
            ):
                self.over[loop] = self.new()  # it may stop before its end
            grown = False
            for name, value in before.items():
                after = self.find(name)
                if after is None:
                    continue
                if (after.kind, after.memory, after.buffers) != (
                    *(value.kind, value.memory, value.buffers),
                ):
                    grown = True
                    self.put(name, self.either([value, after], self.new()))
                else:
                    self.put(name, replace(after, key=self.new()))
            # What a function changed through a reference.
            more = {
                name
                for was, now in zip(entry, self.scopes, strict=False)
                for name, value in was.items()
                if name not in before and name not in own and now[name] != value
            }
            if not grown and not more:
                return
            # A later turn starts from what this one left: once more, with it.
            changed |= more
            del self.events[events:]
            del self.returned[returned:]
            self.waits, self.writes = waits, writes

    def _for(self, node: Any) -> None:
        first = node.child_by_field_name("initializer")
        condition = node.child_by_field_name("condition")
        step = node.child_by_field_name("update")
        body = node.child_by_field_name("body")
        self.scopes.append({})
        if first is not None:
            self.do(first) if first.type == "declaration" else self.value(first)
        moved = self.assigned(step) if step is not None else set()
        inside = self.assigned(body) if body is not None else set()
        own = {n for n in moved - inside if self.find(n) is not None}
        start = {n: self.find(n) for n in sorted(own)}

        def act() -> None:
            loop = self.loops[-1]
            turn = self.key("it")
            for name, value in start.items():
                self.put(name, replace(value, key=turn))  # type: ignore[type-var]
            until = self.value(condition).key if condition is not None else self.new()
            if step is not None:
                self.value(step)
            ends = [self.find(n).key for n in start]  # type: ignore[union-attr]
            begins = [value.key for value in start.values()]  # type: ignore
            self.over[loop] = self.key("over", until, *begins, *ends)
            for name, value in start.items():
                here = (
                    self.key("loop", loop)
                    if len(start) == 1
                    else self.key("loop", loop, name)
                )
                self.put(name, replace(value, key=here))  # type: ignore[type-var]
            if body is not None:
                self.do(body)

        self._loop(node, own, act)
        for name in own:
            self.put(name, replace(self.find(name), key=self.new()))  # type: ignore
        self.scopes.pop()

    def _while(self, node: Any) -> None:
        def act() -> None:
            self.over[self.loops[-1]] = self.new()
            self.scopes.append({})
            for child in node.named_children:
                if child.type == "condition_clause":
                    for part in child.named_children:
                        self.do(part)
                elif node.type != "for_range_loop" or child.type.endswith("statement"):
                    self.do(child)
            self.scopes.pop()

        self._loop(node, set(), act)

    # ---------- declarations ----------

    def declare(self, node: Any) -> None:
        for at, item in enumerate(node.children):
            if node.field_name_for_child(at) != "declarator":
                continue
            param = declarator_of(self.fn.unit, node, item)
            if not param.name:
                continue
            first = item.child_by_field_name("value")
            if item.type == "function_declarator":
                # ``T sum(x);`` reads as a function that takes an ``x``.
                self.scopes[-1][param.name] = self._made(param, None)
                listed = item.child_by_field_name("parameters")
                self._begun(_class(param.type), listed.named_children, item)
                continue
            self.scopes[-1][param.name] = self._made(param, first)

    def _kind(self, told: str) -> str:
        """The class a type names, or what a name for it here stands for."""

        held = self.find(f"type {_class(told)}")
        return held.name if held is not None and held.name else _class(told)

    def _made(self, param: Param, first: Any) -> Value:
        """What a new variable is, from its type and its first value."""

        static = param.memory if param.memory in (NEAR, CONSTANT, OWN) else None
        names = frozenset((param.name,))
        if self.language == "cuda" and static:
            # The array itself, not something that points into the memory.
            kind = "place" if param.array or param.pointer else "element"
            key = self.key("text", param.name, id(param) if not param.array else 0)
            of = self._kind(param.type) if param.array else ""
            return Value(key, kind, frozenset((static,)), names, of)
        if param.array and param.pointer:
            return self._table(param, first)
        if param.array and param.reference and first is not None:
            value = self.expression(first)
            if value.kind in ("place", "element"):
                return replace(value, kind="place", name=self._kind(param.type))
            return Value(self.new(), "unknown", type="*")
        if param.array:
            if first is not None:
                self.value(first)
            memory = param.memory if self.language == "metal" else None
            return Value(
                self.new(),
                "place",
                frozenset((memory or OWN,)),
                names,
                self._kind(param.type),
            )
        if first is None:
            if self.language == "metal" and param.memory and not param.pointer:
                return Value(self.new(), "element", frozenset((param.memory,)), names)
            if param.pointer and self.language == "metal" and param.memory:
                return Value(self.new(), "place", frozenset((param.memory,)), names)
            if param.pointer:
                return Value(self.new(), "unknown", name="unset", type="*")
            if _SCALAR.match(param.type):
                return Value(self.new())
            return Value(self.new(), "object", name=self._kind(param.type))
        if first.type == "argument_list":
            self._begun(_class(param.type), first.named_children, first)
            if len(first.named_children) == 1:
                first = first.named_children[0]
        if param.pointer:
            return self._pointer(param, self.at(first), first)
        if param.reference:
            value = self.expression(first)
            if value.kind == "place" and param.memory:
                return replace(value, memory=frozenset((param.memory,)))
            return value
        value = self.value(first)
        if _SCALAR.match(param.type):
            # An address as a number is still one, if it is made one again.
            return value if value.kind == "place" else Value(value.key)
        if value.kind == "value" and not re.search(r"\b(?:auto|Tensor)\b", param.type):
            return Value(value.key, "object", name=self._kind(param.type), type="?")
        return value

    def _table(self, param: Param, first: Any) -> Value:
        """An array of addresses: what it holds, and not where it stands."""

        values = [
            self.at(one) for one in (first.named_children if first is not None else ())
        ]
        places = [value for value in values if value.kind == "place"]
        memory = frozenset().union(*(value.memory for value in places))
        if self.language == "metal":
            memory = frozenset((param.memory,)) if param.memory else frozenset()
        elif len(places) < len(values):
            memory = frozenset()
        buffers = frozenset().union(*(value.buffers for value in places))
        return Value(self.new(), "table", memory, buffers, param.name)

    def _begun(self, name: str, given: List[Any], node: Any) -> None:
        """An object made with arguments: what its constructor reads."""

        fns = [
            fn
            for fn in self._candidates(name, len(given), "", None, owner=name)
            if fn.sets is not None or fn.body.named_children
        ]
        if fns and name:
            self._into(fns, given, node, None)

    def _set(self, node: Any) -> None:
        """``: rows(n), wait(params, 0)``: what a constructor starts with."""

        name = _last_name(self.words(node.named_children[0]))
        for fields in self.look("fields", self.fn.owner):
            if name in fields:
                name = _class(fields[name].type)
                break
        given = node.named_children[-1].named_children
        if self._candidates(name, len(given), "", None, owner=name):
            self._begun(name, given, node)
            return
        for one in given:
            self.value(one)

    def _pointer(self, param: Param, value: Value, node: Any) -> Value:
        """A pointer variable: in Metal its type says which memory."""

        if value.kind == "functions":
            return value
        if self.language == "metal":
            if param.memory is None:
                return Value(value.key, "unknown", type="*")
            buffers = value.buffers or frozenset((param.name,))
            memory = frozenset((param.memory,))
            return Value(value.key, "place", memory, buffers, _type(param, value))
        if value.kind == "place":
            return replace(value, name=_type(param, value))
        return Value(value.key, "unknown", type="*")

    # ---------- expressions ----------

    def value(self, node: Any) -> Value:
        """An expression's value, read from memory where it stands there."""

        value = self.expression(node)
        if value.kind == "element":
            self.note("in", value, _bare(node))
            key = self.key("load", value.key, self.since())
            if value.memory == {OWN} and value.name:
                return Value(key, "object", name=value.name)
            return Value(key)
        return value

    def _within(self, base: Value, key: int, name: str) -> Value:
        """A field of a struct in memory: an array there is not read, but
        where it is."""

        said = self._fields_with(name, base.name)
        if any(re.search(r"\b(?:static|constexpr)\b", one.type) for one in said):
            return Value(self.key("text", name))  # the compiler's, not the struct's
        kinds = {_class(one.type) for one in said}
        array = bool(said) and all(one.array for one in said)
        return replace(
            base,
            kind="place" if array else "element",
            key=key,
            name=kinds.pop() if len(kinds) == 1 else "",
        )

    def at(self, node: Any) -> Value:
        """An expression as an address: an array in memory is where it is."""

        return self._address(self.expression(node), node)

    def _address(self, value: Value, node: Any) -> Value:
        if value.kind == "element" and self._row(value):
            return replace(value, kind="place")
        if value.kind == "element":
            self.note("in", value, _bare(node))
            return Value(self.key("load", value.key, self.since()), "unknown")
        if self.made[value.key] in _NOWHERE:
            return replace(value, kind="place")  # nothing is read through it
        return value

    def _row(self, value: Value) -> bool:
        """Whether this is ``a[i]`` of an array declared here: taken as an
        address it is a row of it, for one that holds addresses is a table."""

        made, name = self.made[value.key], value.name
        if made[0] not in ("[]", "part") or _ADDRESS.fullmatch(name):
            return False
        while made[0] in ("[]", "part"):
            made = self.made[made[1]]
        return value.memory == {OWN} or (made[0] == "text" and len(made) == 3)

    def expression(self, node: Any) -> Value:
        if node.type in _ACCESSES:
            self.heard.add((self.fn, node.id, len(self.calls)))
        if node.type in ("template_function", "qualified_identifier"):
            same = self._same(node)
            if same is not None:
                return same
        act = getattr(self, "_" + node.type, None)
        if act is not None:
            return act(node)
        if node.type in ("number_literal", "true", "false", "null", "char_literal"):
            return Value(self.key("text", self.words(node)))
        if node.type in ("sizeof_expression", "type_descriptor", "string_literal"):
            return Value(self.key("text", self.words(node)))
        if node.type == "ERROR":
            self.lost(node)
            return Value(self.new(), "unknown")
        if node.type == "gnu_asm_expression":
            return self._assembly(node)
        keys = [
            self.value(child).key
            for child in node.named_children
            if child.type != "comment"
        ]
        return Value(self.key(node.type, *keys) if keys else self.new())

    def _assembly(self, node: Any) -> Value:
        """Instructions written out: ``cp.async.cg.shared.global [%0], [%1]``
        names what it reads and writes itself."""

        code = self.words(node.child_by_field_name("assembly_code"))
        given = [
            node.child_by_field_name(part)
            for part in ("output_operands", "input_operands")
        ]
        outs, ins = (
            (
                [one for one in part.named_children if one.type != "comment"]
                if part is not None
                else []
            )
            for part in given
        )
        operands = [*outs, *ins]
        asked = set()
        for line in re.split(r";|\\n", code):
            if not _ASM_MEMORY.search(line):
                continue
            to = re.findall(r"\[\s*%(\d+)", line)
            ways = ["in"]
            if re.search(r"\bst\.", line):
                ways = ["out"]
            elif re.search(r"\bcp\.async", line):
                ways = ["out", "in"]
            # A prefetch gives the thread nothing.
            known = len(to) == len(ways) and not re.search(
                r"\b(?:atom|red|prefetch\w*)\.", line
            )
            for at, way in zip(to, ways, strict=False):
                if not known or int(at) >= len(operands):
                    known = False
                    break
                one = operands[int(at)].child_by_field_name("value")
                value = self.value(one)
                asked.add(one.id)
                if value.kind == "place":
                    self.note(way, value, one)
                else:
                    self.lost(one)
            if not known:
                self.lost(node)
        for one in ins:
            value = one.child_by_field_name("value")
            if value is not None and value.id not in asked:
                self.value(value)
        for one in outs:
            value = one.child_by_field_name("value")
            if value is not None and value.id not in asked:
                kept = self.expression(value).kind in ("value", "element", "object")
                left = Value(self.new()) if kept else Value(self.new(), "unknown")
                self.change(value, "+=" if '"+' in self.words(one) else "=", left)
        return Value(self.new())

    def _identifier(self, node: Any) -> Value:
        return self._name(self.words(node), node)

    def _type_identifier(self, node: Any) -> Value:
        return self._name(self.words(node), node)

    def _parameter_declaration(self, node: Any) -> Value:
        """An argument the grammar takes for a parameter: ``T sum(x);``."""

        if len(node.named_children) == 1:
            return self.expression(node.named_children[0])
        self.lost(node)
        return Value(self.new(), "unknown")

    def _compound_literal_expression(self, node: Any) -> Value:
        """``float4{a, b}``, or an object made where it is used."""

        kind = " ".join(self.words(node.child_by_field_name("type")).split())
        listed = node.child_by_field_name("value").named_children
        key = self.key("made", kind, *[self.value(one).key for one in listed])
        if _SCALAR.match(kind):
            return Value(key)
        return Value(key, "object", name=_class(kind), type="?" if listed else "")

    def _this(self, node: Any) -> Value:
        return Value(self.key("text", "this"), "object", name=self.fn.owner)

    def _qualified_identifier(self, node: Any) -> Value:
        return Value(self.key("text", "".join(self.words(node).split())))

    def _parenthesized_expression(self, node: Any) -> Value:
        inner = [c for c in node.named_children if c.type != "comment"]
        return self.expression(inner[0]) if len(inner) == 1 else Value(self.new())

    def _comma_expression(self, node: Any) -> Value:
        value = Value(self.new())
        for child in node.named_children:
            value = self.value(child)
        return value

    def _lambda_expression(self, node: Any) -> Value:
        return Value(self.new(), "lambda", node=(node, self.fn))

    def _cast_expression(self, node: Any) -> Value:
        return self.cast(
            node.child_by_field_name("type"), node.child_by_field_name("value")
        )

    def cast(self, kind: Any, inner: Any) -> Value:
        told = "" if kind is None else self.words(kind)
        if "*" not in told and "&" not in told:
            value = self.value(inner)
            return (
                value
                if value.kind == "place"
                else Value(self.key("as", " ".join(told.split()), value.key))
            )
        value = self.expression(inner)
        if "*" in told:
            value = self._address(value, inner)
        if "*" not in told and value.kind in ("value", "object"):
            # A variable of the thread's own, read as another type.
            name = self._kind(told)
            return Value(value.key, "element", frozenset((OWN,)), name=name)
        if value.kind not in ("place", "element"):
            return Value(value.key, "unknown")
        memory = self.fn.unit.said(kind.start_byte, kind.end_byte)
        if self.language == "metal" and memory:
            value = replace(value, memory=frozenset((memory,)))
        unit = re.sub(
            r"\b(?:const|device|constant|threadgroup|thread)\b|[\s*&]", "", told
        )
        key = self.key("as", unit, value.key)
        return replace(value, key=key, name=self._kind(told))

    def _binary_expression(self, node: Any) -> Value:
        left, right = node.child_by_field_name("left"), node.child_by_field_name(
            "right"
        )
        sign = self.words(node.child_by_field_name("operator"))
        one = self.value(left)
        if sign in ("&&", "||") and self.sure(one) is not None:
            return one if self.sure(one) == (sign == "||") else self.value(right)
        if sign in ("&&", "||"):
            asked = self.key("is" if sign == "&&" else "not", one.key)
            when, self.when = self.when, (*self.when, asked)
            two = self.value(right)
            self.when = when
        else:
            two = self.value(right)
        bare = _bare(left)
        if sign == "*" and two.kind == "place" and bare is not left:
            # ``(T) *(device T *) p``: no address is multiplied, this is a cast.
            value = self.element(two, self.key("text", "0"), right)
            self.note("in", value, right)
            return Value(self.key("as", self.words(bare), value.key))
        if sign in ("&", "|") and one.kind == "place" and two.kind == "value":
            return replace(one, key=self.key(sign, one.key, two.key))  # aligned
        if sign in ("+", "-") and "place" in (one.kind, two.kind):
            if one.kind == two.kind:
                return Value(self.key(sign, one.key, two.key))
            place, by = (one, two) if one.kind == "place" else (two, one)
            return replace(
                place, key=self.key("+" if sign == "+" else "-", place.key, by.key)
            )
        if sign in ("+", "-") and "unknown" in (one.kind, two.kind):
            from_ = one if one.kind == "unknown" else two
            return replace(from_, key=self.key(sign, one.key, two.key))
        return Value(self.key(sign, one.key, two.key))

    def _unary_expression(self, node: Any) -> Value:
        sign = self.words(node)[:1]
        value = self.value(node.child_by_field_name("argument"))
        sure = self.sure(value) if sign == "!" else None
        return (
            Value(self.key(sign, value.key)) if sure is None else self.told_as(not sure)
        )

    def _conditional_expression(self, node: Any) -> Value:
        held = self.value(node.child_by_field_name("condition"))
        sure, asked = self.sure(held), held.key
        if sure is not None:
            way = "consequence" if sure else "alternative"
            return self.value(node.child_by_field_name(way))
        ways: List[Value] = []
        for name, yes in (("consequence", True), ("alternative", False)):
            child = node.child_by_field_name(name)
            when = self.when
            self.when = (*when, self.key("is" if yes else "not", asked))
            ways.append(self.value(child))
            self.when = when
        key = self.key("?", asked, ways[0].key, ways[1].key)
        if {way.kind for way in ways} == {"value"}:
            return Value(key)
        return self.either(ways, key)

    def _pointer_expression(self, node: Any) -> Value:
        inner = node.child_by_field_name("argument")
        if self.words(node.child_by_field_name("operator")) == "&":
            value = self.expression(inner)
            if value.kind == "element":
                made = self.made[value.key]
                if made[0] == "[]":
                    key = (
                        made[1]
                        if self.made[made[2]] == ("text", "0")
                        else self.key("+", made[1], made[2])
                    )
                    return replace(value, kind="place", key=key)
                return replace(value, kind="place", key=self.key("&", value.key))
            if value.kind in ("value", "object"):
                key = self.key("&", value.key)
                return Value(key, "place", frozenset((OWN,)), name=value.name)
            return value
        return self.element(self.at(inner), self.key("text", "0"), node)

    def element(self, base: Value, index: int, node: Any) -> Value:
        if base.kind == "place":
            made = self.made[base.key]
            if self.made[index] == ("text", "0") and made[0] == "+":
                return replace(
                    base, kind="element", key=self.key("[]", made[1], made[2])
                )
            return replace(base, kind="element", key=self.key("[]", base.key, index))
        if base.kind == "element":
            return replace(base, key=self.key("part", base.key, index))
        if base.kind == "table":
            key = self.key("[]", base.key, index, self.since())
            if not base.memory:
                return Value(key, "unknown")
            buffers = base.buffers or frozenset((base.name,))
            return Value(key, "place", base.memory, buffers)
        if base.kind == "functions":
            return base
        if base.kind == "unknown":
            self.lost(node)
            return Value(self.key("[]", base.key, index), "unknown")
        return Value(self.key("[]", base.key, index))

    def _subscript_expression(self, node: Any) -> Value:
        inner = node.child_by_field_name("argument")
        listed = node.child_by_field_name("indices")
        base = self.expression(inner)
        if base.kind == "value" and self._unnamed(inner):
            self.lost(node)
        keys = [self.value(child).key for child in listed.named_children]
        return self.element(
            base, keys[0] if len(keys) == 1 else self.key("at", *keys), node
        )

    def _unnamed(self, node: Any) -> bool:
        """A name nothing in sight declares, such as a table a macro makes."""

        name = self.words(node)
        return (
            node.type == "identifier"
            and self.find(name) is None
            and not self.look("outside", name)
            and not (self.fn.owner and self.look("field", name))
        )

    def _field_expression(self, node: Any) -> Value:
        inner = node.child_by_field_name("argument")
        name = self.words(node.child_by_field_name("field"))
        stands = self.find("".join(self.words(node).split()))
        if stands is not None:
            return stands
        arrow = any(child.type == "->" for child in node.children)
        base = self.at(inner) if arrow else self.expression(inner)
        if inner.type == "this" and self.this is not None:
            return self._within(self.this, self.key("field", base.key, name), name)
        if inner.type == "this" or base.kind == "object":
            return self._part(base, name)
        if base.kind == "place" and arrow:
            key = self.key(
                "field", self.key("[]", base.key, self.key("text", "0")), name
            )
            return self._within(base, key, name)
        if base.kind == "element":
            return self._within(base, self.key("field", base.key, name), name)
        if base.kind == "given":
            return self._given(base, name)
        if base.kind == "unknown":
            if arrow:
                self.lost(node)
            return Value(self.key("field", base.key, name), "unknown")
        kind = "value" if _PART.match(name) else "unknown"
        return Value(self.key("field", base.key, name), kind)

    def _part(self, base: Value, name: str) -> Value:
        """A field of an object of the thread's own."""

        for held, value in base.node or ():
            if held == name:
                return value
        said = [
            fields[name] for fields in self._class_of(base.name) if name in fields
        ] or self.look("field", name)
        ways = {(one.pointer or one.reference, one.array) for one in said}
        if len(ways) != 1:
            return Value(self.new(), "unknown")
        return self._field_of(said[0], ("field", base.key, name))

    def _class_of(self, name: str) -> List[Dict[str, Param]]:
        """The fields of a class, or of what a name for it stands for."""

        queue, seen = [name] if name else [], set()
        while queue:
            here = queue.pop(0)
            if here in seen:
                continue
            seen.add(here)
            found = self.look("fields", here)
            if found:
                return found
            queue += [_class(kind) for kind in self.look("aliases", here)]
        return []

    def _fields_with(self, name: str, kind: str) -> List[Param]:
        """How a struct, or one it is made from, declares a field; how every
        struct does where that one is not in the project."""

        queue, seen = [kind], set()
        while queue:
            here = queue.pop()
            if not here or here in seen:
                continue
            seen.add(here)
            found = [f[name] for f in self.look("fields", here) if name in f]
            if found:
                return found
            queue += [base for bases in self.look("bases", here) for base in bases]
        return self.look("field", name)

    def _given(self, base: Value, name: str) -> Value:
        """A field of the struct a kernel is started with: a pointer there can
        only be one to far memory, for the host has no other to give."""

        key, way = self.key("field", base.key, name), f"{base.name}.{name}"
        said = self._fields_with(name, base.type)
        if said and all(one.pointer for one in said):
            if self.language == "cuda":
                return Value(key, "place", frozenset((FAR,)), frozenset((way,)))
            return Value(key, "unknown")
        if any(one.pointer for one in said):
            return Value(key, "unknown")
        if said and not any(_SCALAR.match(one.type) or one.array for one in said):
            return Value(key, "given", name=way, type=_class(said[0].type))
        return Value(key)

    # ---------- changes ----------

    def _assignment_expression(self, node: Any) -> Value:
        named = re.fullmatch(
            r"(\w+)\s*\(\s*&\s*(\w+)\s*\)\s*\[[^][]*\]",
            self.words(node.child_by_field_name("left")),
        )
        if named and self.find(named.group(2)) is None:
            # ``char (&bytes)[16] = ...``: another name for an array.
            value = self.expression(node.child_by_field_name("right"))
            known = value.kind in ("place", "element")
            self.scopes[-1][named.group(2)] = (
                replace(value, kind="place", name=self._kind(named.group(1)))
                if known
                else Value(self.new(), "unknown", type="*")
            )
            return value
        left = node.child_by_field_name("left")
        sign = self.words(node.child_by_field_name("operator"))
        right = self.value(node.child_by_field_name("right"))
        return self.change(left, sign, right)

    def _update_expression(self, node: Any) -> Value:
        sign = self.words(node.child_by_field_name("operator"))
        one = Value(self.key("text", "1"))
        return self.change(node.child_by_field_name("argument"), sign[0] + "=", one)

    def change(self, left: Any, sign: str, right: Value) -> Value:
        left = _bare(left)
        if left.type == "call_expression":
            # ``tensor.data() = tensor.data() + n`` moves the accessor on.
            of = left.child_by_field_name("function")
            inner = of.child_by_field_name("argument") if of is not None else None
            if inner is not None and inner.type == "identifier":
                if self.words(of.child_by_field_name("field")) == "data":
                    held = self.find(self.words(inner))
                    if held is not None:
                        self.put(self.words(inner), replace(held, key=right.key))
                        return right
        target = self.expression(left)
        if target.kind == "element":
            if sign != "=":
                self.note("in", target, left)
            self.note("out", target, left)
            return Value(right.key if sign == "=" else self.new())
        if left.type == "identifier":
            name = self.words(left)
            if sign != "=":
                key = self.key(sign[:-1], target.key, right.key)
                right = replace(target, key=key)
            elif target.kind == "value" and right.kind != "unknown":
                right = right if right.kind in ("value", "place") else Value(right.key)
            self.put(name, right)
            return right
        if left.type == "subscript_expression" and right.kind == "place":
            name = self.words(left.named_children[0])
            held = self.find(name)
            if held is not None and held.kind == "table":
                memory = (
                    held.memory
                    if self.language == "metal"
                    else (held.memory | right.memory)
                )
                buffers = held.buffers | right.buffers
                self.writes += 1
                self.put(name, replace(held, memory=memory, buffers=buffers))
                return right
        base = left
        while base.type in ("subscript_expression", "field_expression") and (
            base.named_children
        ):
            base = base.named_children[0]
        if target.kind == "unknown" and left.type != "field_expression":
            return Value(self.new())
        if base.type == "identifier":
            name = self.words(base)
            held = self.find(name)
            if held is not None and held.memory <= {OWN}:
                if left.type == "field_expression" and right.kind == "place":
                    self.scopes[-1]["".join(self.words(left).split())] = right
                if held.kind != "place":
                    self.put(name, replace(held, key=self.new()))
        return Value(self.new())

    # ---------- calls ----------

    def _call_expression(self, node: Any) -> Value:
        of = node.child_by_field_name("function")
        listed = node.child_by_field_name("arguments")
        given = self._spread(c for c in listed.named_children if c.type != "comment")
        if of.type == "parenthesized_expression":
            inner = of.named_children[0]
            if inner.type == "pointer_expression":  # ``(*run)(x)``
                held = self.expression(inner)
                if held.kind == "functions":
                    return self._applied(held, given, node)
            if len(given) == 1:  # ``(float4)(x)``
                return self.cast(inner, given[0])
            keys = [self._passed(one).key for one in given]
            return Value(self.key("call", self.words(of), *keys))
        if of.type in (
            *("compound_literal_expression", "lambda_expression", "call_expression"),
        ):
            # ``unroll<6>{}(load)``: an object without a name.
            return self._applied(self.expression(of), given, node)
        receiver, name, scope = self._called(of)
        if receiver is not None and self.language == "metal":
            texture = self._texture(receiver)
            if texture is not None:
                return self._texel(name, texture, given, node, receiver)
        if name in _CASTS and len(given) == 1:
            kind = next(iter(_find(of, "type_descriptor")), None)
            return self.cast(kind, given[0])
        if receiver is None and not scope:
            held = self.find(name)
            if held is not None and of.type == "template_function":
                # ``i < size<0>(t)`` reads as a call of a function ``i``.
                if _asks(self.words(of).partition("<")[2].partition("<")[0].strip()):
                    return Value(self.new())
            if held is not None:
                return self._applied(held, given, node)
        if name in ("forward", "move") and scope == "std" and len(given) == 1:
            return self.expression(given[0])
        if _asks(name):
            return Value(self.key("text", "".join(self.words(node).split())))
        if len(given) == 1 and re.fullmatch(r"u?intptr_t|size_t", name):
            return Value(self.key("as", name, self.value(given[0]).key))
        if name in _WAITS:
            self.waits += 1
            return Value(self.new())
        library = scope.split("::")[0] in ("cute", "cutlass", "cg", "metal")
        if not library and name in self.fn.given and receiver is None:
            return self._handed(self.fn.given[name], given, node)
        fns = [] if library else self._candidates(name, len(given), scope, receiver)
        if fns:
            while of.type == "qualified_identifier":
                of = of.child_by_field_name("name")
            return self._into(fns, given, node, receiver, self._types(of))
        if receiver is None and not scope and self._macro(name, given):
            return Value(self.new())
        if receiver is None:
            made = self._bundle(name, given)
            if made is not None:
                return made
        if not library and any(
            param.pointer or param.array
            for path in dict.fromkeys((self.kernel.path, self.fn.path))
            for fn in self.library.named(name, path, self.language)
            for param in fn.params
        ):
            # A function of the project's, but none that takes what this gives.
            self.lost(node)
        return self._foreign(name, receiver, given, node)

    def _texture(self, node: Any) -> Optional[Value]:
        node = _bare(node)
        held = self.find(self.words(node)) if node.type == "identifier" else None
        known = held is not None and held.kind == "place" and _TEXTURE.match(held.name)
        return held if known else None

    def _texel(
        self, name: str, on: Value, given: List[Any], node: Any, receiver: Any
    ) -> Value:
        """What a method of a texture does with one of its elements."""

        keys = [self.value(one).key for one in given]
        if name == "fence":  # what was written is read again only after it
            self.waits += 1
            return Value(self.new())
        ways = _TEXELS.get(name)
        if ways is None and name.startswith("atomic_"):
            ways = ("in", "out")
        if ways is None:
            if not re.match(r"get_|is_null_", name):
                self.lost(node)
            return Value(self.key("call", name, on.key, *keys))
        # ``write(colour, at)`` is where ``read(at)`` is; a sampler takes
        # several elements together, and is the same only with all it was given.
        if ways == ("out",) and name == "write":
            keys = keys[1:]
        kind = "texel" if name in ("read", "write") else name
        value = replace(on, kind="element", key=self.key(kind, on.key, *keys), name="")
        for way in ways:
            self.note(way, value, receiver if ways == ("out",) else node)
        return Value(self.key("load", value.key, self.since()))

    def _spread(self, given: Iterable[Any]) -> List[Any]:
        """``run(ARGS)``: a macro that stands for a list of names, as those."""

        listed: List[Any] = []
        for one in given:
            names: List[Any] = []
            if one.type == "identifier" and self.find(self.words(one)) is None:
                names = self.fn.unit.listed(self.words(one), one)
            listed += names or [one]
        return listed

    def _bundle(self, name: str, given: List[Any]) -> Optional[Value]:
        """An object made with functions, ``funcs(4, load<T>, store<T>)``: which
        of its fields holds which, where its constructor only sets them."""

        if not given:
            made = self.look("fields", name)
            return Value(self.new(), "object", name=name) if made else None
        if not any(
            one.type in ("identifier", "template_function", "null") for one in given
        ):
            return None
        makers = self._candidates(name, len(given), "", None, owner=name)
        if len(makers) != 1 or makers[0].sets is None:
            return None
        values = [self.value(one) for one in given]
        by = {p.name: v for p, v in zip(makers[0].params, values, strict=False)}
        fields = []
        for one in _find(makers[0].sets, "field_initializer"):
            words = [makers[0].unit.words(part) for part in one.named_children]
            value = by.get(words[-1].strip("(){} "))
            if value is not None and value.kind == "functions":
                fields.append((words[0], value))
            elif value is None or value.kind not in ("value", "functions"):
                return Value(self.new(), "unknown")
        return Value(self.new(), "object", name=name, node=tuple(fields))

    def _macro(self, name: str, given: List[Any]) -> bool:
        """``SWAP(a[i], a[j])``: a macro that gives its arguments new values."""

        sets = self.library.sets(name, self.kernel.path)
        changed = [one for at, one in enumerate(given) if at in sets]
        for one in given if changed else ():
            self.value(one) if one in changed else self._passed(one)
        for one in changed:
            self.change(one, "=", Value(self.new()))
        return bool(changed)

    def _called(self, of: Any) -> Tuple[Any, str, str]:
        """What a call is on, the function's name and what stands before it."""

        receiver, scope = None, ""
        while True:
            if of.type == "field_expression":
                receiver = of.child_by_field_name("argument")
                of = of.child_by_field_name("field")
            elif of.type == "qualified_identifier":
                before = of.child_by_field_name("scope")
                told = (
                    re.sub(r"<.*", "", self.words(before), flags=re.S) if before else ""
                )
                scope = f"{scope}::{told}".strip(":")
                of = of.child_by_field_name("name")
            elif of.type == "dependent_name":
                of = of.named_children[0]
            elif of.type in ("template_function", "template_method", "template_type"):
                of = of.child_by_field_name("name")
            else:
                break
            if of is None:
                return receiver, "", scope
        return receiver, self.words(of), scope

    def _candidates(
        self, name: str, count: int, scope: str, receiver: Any, owner: str = ""
    ) -> List[Fn]:
        seen = {
            fn
            for path in {self.kernel.path, self.fn.path}
            for fn in self.library.named(name, path, self.language)
        }
        fns = [fn for fn in seen if fn.takes(count)]
        if owner:
            fns = [fn for fn in fns if fn.owner == owner]
        elif receiver is not None:
            fns = [fn for fn in fns if fn.owner]
            on = self.expression(receiver) if receiver.type == "identifier" else None
            if on is not None and on.kind == "object" and on.name:
                mine = [fn for fn in fns if fn.owner == on.name]
                fns = mine or fns
        else:
            last = scope.rpartition("::")[2]
            mine = [fn for fn in fns if fn.owner and fn.owner == last]
            if mine:
                fns = mine
            elif not scope:
                fns = [fn for fn in fns if fn.owner in ("", self.fn.owner)]
        return sorted(fns, key=lambda fn: (fn.path, fn.start))

    def _applied(self, held: Value, given: List[Any], node: Any) -> Value:
        """``tensor(i, j)``, a lambda, or an object called as a function."""

        if held.kind == "lambda":
            return self._lambda(held, given, node)
        if held.kind == "functions":
            return self._one_of(held, given, node)
        whole = any(re.search(r"(^|\W)_(\W|$)", self.words(one)) for one in given)
        values = [self.value(one) for one in given]
        keys = [value.key for value in values]
        if held.kind == "place":
            if whole:
                return replace(held, key=self.key("view", held.key, *keys))
            index = keys[0] if len(keys) == 1 else self.key("at", *keys)
            return self.element(held, index, node)
        if held.kind == "unknown":
            self.lost(node)
            return Value(self.new(), "unknown")
        if held.kind == "object":
            fns = self._candidates("operator()", len(given), "", None, held.name)
            if fns:
                return self._into(fns, given, node, None)
        if self._may_point(held):
            self.lost(node)
            return Value(self.new(), "unknown")
        for one, value in zip(given, values, strict=False):
            if value.kind == "unknown" or (
                value.kind == "place" and value.memory != {OWN}
            ):
                # A function kept in a variable: which one is not known.
                self.lost(one, value)
        return Value(self.key("applied", held.key, *keys))

    def _may_point(self, held: Value) -> bool:
        """Whether what is called as a function may hold an address, by the
        fields of its class, or by where it is from."""

        if held.kind == "value":
            return self.made[held.key][0] == "call"
        said = self._class_of(held.type if held.kind == "given" else held.name)
        if not said:
            return bool(held.type)
        return any(
            one.pointer or one.reference for fields in said for one in fields.values()
        )

    def _lambda(self, held: Value, given: List[Any], node: Any) -> Value:
        """Runs a lambda where it is called: in the function that wrote it, or
        in one that this was handed to."""

        inner, home = held.node
        frame = next((f for f in reversed(self.frames) if f.fn is home), None)
        here = home is self.fn
        body = inner.child_by_field_name("body")
        if len(self.calls) > MAX_DEPTH or not (here or frame):
            self.lost(node)
            for one in given:
                self.value(one)
            return Value(self.new(), "unknown")
        head = inner.child_by_field_name("declarator")
        listed = head and head.child_by_field_name("parameters")
        names, texts = {}, []
        for param, one in zip(
            listed.named_children if listed else (), given, strict=False
        ):
            item = param.child_by_field_name("declarator")
            if item is not None:
                told = declarator_of(home.unit, param, item)
                text, names[told.name] = self._bound(told, one)
                texts.append((text, names[told.name]))
        returned, self.returned = self.returned, []
        when, calls = self.when, self.calls
        at = node.start_point[0] + 1
        self.calls = (*calls, Call(home, self.fn.path, at, tuple(texts)))
        mine = _Frame(self.fn, self.scopes, self.this)
        changed: Dict[str, Value] = {}
        if not here and frame is not None:
            self.frames.append(mine)
            self.fn, self.scopes, self.this = home, frame.scopes, frame.this
            # How often it ran before is up to the function that runs it: what
            # it changes is known only by the memory it is in.
            for name in self.assigned(body):
                value = self.find(name)
                if value is not None:
                    changed[name] = replace(value, key=self.new())
                    self.put(name, changed[name])
        self.scopes.append(names)
        try:
            self.block(body)
        finally:
            self.when, self.calls = when, calls
            self.scopes.pop()
            back, self.returned = self.returned, returned
            if not here and frame is not None:
                for name, value in changed.items():
                    after = self.find(name)
                    if after is not None:
                        self.put(name, self.either([value, after], self.new()))
                frame.scopes = self.scopes
                self.frames.pop()
                self.fn, self.scopes, self.this = mine.fn, mine.scopes, mine.this
        return self._result(back)

    def _result(self, returned: List[Value]) -> Value:
        if len(returned) == 1:
            return returned[0]
        return self.either(returned, self.new()) if returned else Value(self.new())

    def _passed(self, one: Any) -> Value:
        """An argument of something not followed: an address goes to memory
        there, in a way that is not known."""

        value = self.value(one)
        if value.kind in ("place", "lambda", "functions") or self._holds(value):
            self.lost(one, value)
        return value

    def _handed(self, takes: List[Param], given: List[Any], node: Any) -> Value:
        """A function given as a template argument: its body is chosen where
        the kernel is named, but what it may do to each argument is said."""

        for param, one in zip_longest(takes[: len(given)], given):
            if param is None or not (param.pointer or param.reference):
                self._passed(one)
                continue
            value = self.at(one) if param.pointer else self.expression(one)
            if value.kind in ("place", "element") and param.const:
                self.note("in", value, one)
            elif value.kind in ("place", "element", "unknown", "lambda", "functions"):
                self.lost(one, value)
        return Value(self.new())

    def _foreign(self, name: str, receiver: Any, given: List[Any], node: Any) -> Value:
        """A function whose body is not in the project."""

        if receiver is not None:
            on = self.expression(receiver)
        else:
            on = None
        if name in _VIEWS:
            if given and (receiver is None or name.startswith(("partition", "retile"))):
                value = self.at(given[0])
                keys = [self.value(one).key for one in given[1:]]
            elif on is not None:
                value, keys = on, []
                if name in ("data", "get"):
                    return value  # the same address, said another way
            else:
                return Value(self.new(), "unknown")
            if value.kind != "place":
                if value.kind == "unknown":
                    return replace(value, key=self.new())
                return Value(self.new())
            of = self.key("text", self.words(node.child_by_field_name("function")))
            return replace(value, key=self.key("view", value.key, of, *keys))
        if name in _INTO:
            value = self.at(given[0]) if given else Value(self.new())
            buffers = value.buffers or frozenset((_plain(self.words(node)),))
            return Value(value.key, "place", frozenset((_INTO[name],)), buffers)
        if name in _MAKES:
            keys = [self.at(one).key for one in given]
            if name == "make_identity_tensor":
                return Value(self.key(name, *keys))  # coordinates, no storage
            return Value(self.new(), "place", frozenset((OWN,)))
        if name == "make_tensor":
            values = [self.at(one) for one in given]
            if values and values[0].kind == "place":
                key = self.key("view", *(value.key for value in values))
                return replace(values[0], key=key)
            if values and values[0].kind == "unknown":
                return Value(self.new(), "unknown")
            return Value(self.new(), "place", frozenset((OWN,)))
        if receiver is not None and self.language == "metal" and name in _TEXELS:
            for one in given:
                self.value(one)
            self.lost(node)  # a texture kept in an array or a structure
            return Value(self.new())
        if receiver is None and self.language == "cuda" and _FETCH.match(name):
            for one in given:
                self.value(one)
            self.lost(node)
            return Value(self.new())
        reads, writes = self._does(name, len(given))
        if reads is not None:
            for at, one in enumerate(given):
                value = self.at(one) if at in (*reads, *writes) else self._passed(one)
                if value.kind == "unknown" and at in (*reads, *writes):
                    self.lost(one)
                if value.kind == "place" and at in (*reads, *writes):
                    at in reads and self.note("in", value, one)
                    at in writes and self.note("out", value, one)
            return Value(self.new())
        keys, moved = [], frozenset()
        for one in given:
            if one.type == "pointer_expression" and one.named_children:
                # ``next(&state)`` may leave another value there.
                named = self.words(one.named_children[0])
                kept = self.find(named)
                if kept is not None and kept.kind in ("value", "object"):
                    self.put(named, replace(kept, key=self.new()))
            value = self.value(one)
            keys.append(value.key)
            if value.kind in ("lambda", "functions"):
                self.lost(one)  # what runs it is not read
            if value.memory != {OWN} if value.kind == "place" else self._holds(value):
                self.lost(one, value)
                moved |= value.buffers
        if (
            on.memory != {OWN}
            if on is not None and on.kind in ("place", "element")
            else on is not None and self._holds(on)
        ):
            self.lost(node, on)
            moved |= on.buffers
        if moved or (on is not None and on.kind == "unknown"):
            return Value(self.new(), "unknown", buffers=moved)
        text = name + (f"@{on.key}" if on is not None else "")
        kind = next(
            iter(_find(node.child_by_field_name("function"), "template_argument_list")),
            None,
        )
        text += self.words(kind) if kind is not None else ""
        return Value(self.key("call", text, *keys))

    @staticmethod
    def _holds(value: Value) -> bool:
        """Whether something not known is an address, or made of one, as Metal's
        ``tensor(p, ...)`` is: what takes it goes to memory."""

        return value.kind == "unknown" and (bool(value.buffers) or value.type == "*")

    def _does(self, name: str, count: int) -> Any:
        """Which arguments of a known function are read, and which written."""

        if name in _KNOWN:
            return _KNOWN[name]
        if _ATOMIC.match(name):
            return (0,), (0,)
        if name == "copy" and count in (2, 3):
            return (count - 2,), (count - 1,)
        if name == "gemm" and count in (3, 4):
            return (count - 3, count - 2), ()
        return None, ()

    def _bound(self, param: Param, one: Any) -> Tuple[str, Value]:
        """An argument as the parameter it becomes."""

        text = " ".join(self.words(one).split())
        if param.pointer and param.array:
            value = self.at(one)
            if value.kind != "table":
                value = Value(value.key, "unknown")
            return text, value
        if param.array:
            value = self.expression(one)
            if value.kind == "element":  # a row of an array of arrays
                return text, replace(value, kind="place")
        if param.pointer or param.array:
            value = self.at(one)
            if self.language == "metal" and param.memory and param.pointer:
                buffers = value.buffers or frozenset((param.name,))
                memory = frozenset((param.memory,))
                kind = _type(param, value)
                return text, Value(value.key, "place", memory, buffers, kind)
            if value.kind == "place":
                return text, replace(value, name=_type(param, value))
            if value.kind in ("unknown", "functions"):
                return text, value
            return text, Value(value.key, "unknown", type="*")
        if param.reference and not (param.const and _SCALAR.match(param.type)):
            return text, self.expression(one)
        # A number is read where it is given, though it is told to be one kept.
        value = self.value(one)
        if _SCALAR.match(param.type) and value.kind != "place":
            value = Value(value.key)
        return text, value

    def _into(
        self,
        fns: List[Fn],
        given: List[Any],
        node: Any,
        receiver: Any,
        types: Tuple[str, ...] = (),
    ) -> Value:
        """Reads what a function of the project does with its arguments. Of
        several with one name, only what all of them do is known."""

        around = {call.fn for call in self.calls}
        if len(self.calls) > MAX_DEPTH or any(fn in around for fn in fns):
            for one in given:
                value = self.value(one)
                value.kind == "place" and self.lost(one, value)
            return Value(
                self.new(), "unknown" if len(self.calls) > MAX_DEPTH else "value"
            )
        if len(fns) > 1:
            fns = self._fitting(fns, given) or fns
        if all(self.library.counts(fn, self.kernel.path) for fn in fns):
            self.entered.update(fns)
            on = [self.expression(receiver).key] if receiver is not None else []
            keys = [value.key for _, value in self._taken(fns[0], given)]
            return Value(self.key("call", fns[0].name, *on, *keys))
        line = node.start_point[0] + 1
        if len(fns) == 1:
            return self._one(fns[0], given, line, receiver, types=types)
        start = len(self.events)
        told: List[Tuple[List[Event], Value]] = []
        near: List[Dict[Fn, Set[Tuple[int, str, str]]]] = []
        entered, heard, nearby = self.entered, self.heard, self.nearby
        gone: List[Tuple[Set[Fn], Set[Tuple[Fn, int, int]]]] = []
        for fn in fns[:MAX_WAYS]:
            mark = len(self.events)
            before = [dict(scope) for scope in self.scopes]
            self.entered, self.heard, self.nearby = set(), set(), {}
            result = self._one(fn, given, line, receiver, types=types)
            told.append((self.events[mark:], result))
            gone.append((self.entered, self.heard))
            del self.events[mark:]
            near.append(self.nearby)
            if fn is not fns[:MAX_WAYS][-1]:
                self.scopes = before
        # What each of them does to memory, in words that can be compared.
        does = [
            {(e.way, e.value.memory, e.value.buffers) for e in events}
            for events, _ in told
        ]
        all_ = set.intersection(*does)
        self.events.extend(
            e for e in told[0][0] if (e.way, e.value.memory, e.value.buffers) in all_
        )
        same = len(fns) <= MAX_WAYS and all(one == all_ for one in does)
        depth = len(self.calls)
        self.entered, self.heard, self.nearby = entered, heard, nearby
        if same:
            # Whichever of them it is, its own lines do this too. Under a key
            # of its own, for only one of them is run.
            for events, _ in told[1:]:
                for e in events:
                    if not any(call.fn in self.told for call in e.calls[depth:]):
                        continue
                    key = self.key("one", e.value.key, self.new())
                    value = replace(e.value, key=key)
                    self.events.append(
                        replace(e, value=value, above=max(e.above, depth))
                    )
            entered.update(*(some for some, _ in gone))
            heard.update(*(some for _, some in gone))
            for some in near:
                for fn, keys in some.items():
                    nearby.setdefault(fn, set()).update(keys)
        else:
            # None of them is known to be run, but for what led to the call.
            heard.update(
                one
                for one in set.intersection(*(some for _, some in gone))
                if one[2] <= depth
            )
            self.lost(node)
        results = [result for _, result in told]
        if len({(r.kind, r.memory, r.buffers) for r in results}) == 1:
            return replace(results[0], key=results[0].key if start else self.new())
        return Value(self.new(), "unknown")

    def _one_of(self, held: Value, given: List[Any], node: Any) -> Value:
        """Calls one of several functions, as ``get_load<type>()`` chooses it
        where the kernel is compiled. Each is read as if it were the one; of the
        line that calls it, only what all of them do is known."""

        fns, every, types = [], True, []
        around = {call.fn for call in self.calls}
        for text in sorted(held.node):
            name, _, told = text.partition("<")
            named = [
                fn
                for fn in self._candidates(name, len(given), "", None)
                if fn not in around
            ]
            fns += named if len(named) == 1 else []
            types += [tuple(told.split(","))] if len(named) == 1 else []
            every = every and len(named) == 1
        if not fns or len(self.calls) > MAX_DEPTH:
            self.lost(node)
            for one in given:
                self.value(one)
            return Value(self.new(), "unknown")
        if len(fns) == 1 and every:
            return self._into(fns, given, node, None, types[0])
        line, depth = node.start_point[0] + 1, len(self.calls)
        taken = self._taken(fns[0], given)
        waits, above = self.waits, self.above
        ways, ends, does, results = [], [], [], []
        for at, fn in enumerate(fns):
            mark, self.waits, self.above = len(self.events), waits, depth
            # Its line as text: a number in a key names another key.
            picked = self.key("picked", fn.path, str(fn.start), types[at])
            one = self.key("is", picked)
            try:
                ways.append(
                    self.under(
                        one,
                        lambda fn=fn, at=at: results.append(  # type: ignore[misc]
                            self._one(fn, given, line, None, taken, types[at])
                        ),
                    )
                )
            finally:
                self.above = above
            ends.append(self.waits)
            does.append(
                {
                    (e.way, _what(self, e, depth - 1), e.value.memory): e
                    for e in reversed(self.events[mark:])
                }
            )
        self.waits = waits if waits in ends else max(ends)
        self.join(ways)
        for what, event in does[0].items():
            if event.way != "?" and all(what in one for one in does):
                key = self.key("one", event.value.key, self.new())
                self.events.append(
                    Event(
                        event.way,
                        replace(event.value, key=key),
                        line,
                        what[1],
                        self.loops,
                        self.when,
                        self.waits,
                        self.calls,
                        above,
                    )
                )
        if (
            not every
            or any(one.keys() != does[0].keys() for one in does)
            or any(way == "?" for way, _, _ in does[0])
        ):
            self.lost(node)
        return self.either(results, self.new())

    def _fitting(self, fns: List[Fn], given: List[Any]) -> List[Fn]:
        """The functions whose parameters can take these arguments."""

        events, writes, waits = len(self.events), self.writes, self.waits
        before = [dict(scope) for scope in self.scopes]
        values = [self.expression(one) for one in given]
        del self.events[events:]
        self.writes, self.waits, self.scopes = writes, waits, before

        def fits(param: Param, value: Value) -> bool:
            if value.kind == "place":
                asks = frozenset((param.memory,)) if param.memory else value.memory
                if param.pointer and value.memory and value.memory != asks:
                    return False
                return param.pointer or param.array or not _SCALAR.match(param.type)
            if value.kind == "value":
                return not param.pointer
            if (
                value.kind == "object"
                and value.name
                and self.look("fields", value.name)
            ):
                told = _class(param.type)
                return told == value.name or not self.look("fields", told)
            return True

        return [
            fn
            for fn in fns
            if all(
                fits(param, value)
                for param, value in zip(fn.params, values, strict=False)
            )
        ]

    def _on(self, fn: Fn, receiver: Any) -> Optional[Value]:
        """The struct in memory that a method is called on, if it is in one."""

        if receiver is None:
            return self.this if fn.owner and fn.owner == self.fn.owner else None
        if not fn.owner or next(iter(_find(receiver, "call_expression")), None):
            return None
        on = self.expression(receiver)
        if on.memory in (frozenset(), frozenset((OWN,))):
            return None
        if on.kind == "place" and receiver.next_sibling.type == "->":
            key = self.key("[]", on.key, self.key("text", "0"))
            return replace(on, kind="element", key=key)
        return on if on.kind == "element" else None

    def _taken(self, fn: Fn, given: List[Any]) -> List[Tuple[str, Value]]:
        """What a function is called with, as its parameters take it."""

        for one in given[len(fn.params) :]:
            value = self.value(one)  # ``args...``, known only as a whole
            if value.kind == "place" or self._holds(value):
                self.lost(one, value)
        return [
            self._bound(param, one)
            for param, one in zip(fn.params, given, strict=False)
        ]

    def _one(
        self,
        fn: Fn,
        given: List[Any],
        line: int,
        receiver: Any,
        taken: Optional[List[Tuple[str, Value]]] = None,
        types: Tuple[str, ...] = (),
    ) -> Value:
        told = self._taken(fn, given) if taken is None else list(taken)
        names: Dict[str, Value] = {}
        for name, kind in zip(fn.asks, types, strict=False):
            if kind in ("true", "false"):
                names[name] = self.told_as(kind == "true")
            elif kind:
                names[f"<{name}>"] = Value(self.key("text", kind), name=kind)
        back: List[Tuple[str, str]] = []
        for param, one, (text, value) in zip(fn.params, given, told, strict=False):
            names[param.name] = value
            if param.reference and one.type == "identifier":
                back.append((param.name, text))
        for param in fn.params[len(given) :]:
            names[param.name] = Value(self.new())
        on = self._on(fn, receiver)
        if on is not None and receiver is not None:
            told.append((" ".join(self.words(receiver).split()), on))
        mine = _Frame(self.fn, self.scopes, self.this)
        held = self.returned, self.calls, self.when
        call = Call(fn, self.fn.path, line, tuple(told))
        self.entered.add(fn)
        self.frames.append(mine)
        self.fn, self.scopes, self.returned, self.this = fn, [names], [], on
        self.calls = (*self.calls, call)
        try:
            for one in fn.sets.named_children if fn.sets is not None else ():
                if one.type == "field_initializer":
                    self._set(one)
            self.block(fn.body)
            after, returned = self.scopes[0], self.returned
        finally:
            self.frames.pop()
            self.fn, self.scopes, self.this = mine.fn, mine.scopes, mine.this
            self.returned, self.calls, self.when = held
        for name, text in back:
            if self.find(text) is not None and name in after:
                self.put(text, after[name])
        if receiver is not None and receiver.type == "identifier":
            on = self.find(self.words(receiver))
            if on is not None and on.kind == "object":
                self.put(self.words(receiver), replace(on, key=self.new()))
        return self._result(returned)


def _type(param: Param, value: Value) -> str:
    """What a pointer points to, by its own type, or by what it was given."""

    kind = _class(param.type)
    return value.name if kind in ("", "auto", "void", "char", "T") else kind


def _jumps(node: Any) -> bool:
    """Whether a branch always leaves: nothing after it runs."""

    while node is not None and node.type == "compound_statement":
        inner = [c for c in node.named_children if c.type != "comment"]
        node = inner[-1] if inner else None
    return node is not None and node.type in (
        *("return_statement", "break_statement", "continue_statement"),
    )


def _class(kind: str) -> str:
    kind = re.sub(r"\b(?:const|constexpr|static|typename|struct)\b|[&*]", " ", kind)
    names = re.findall(r"\w+", re.sub(r"<.*", "", kind, flags=re.S))
    return names[-1] if names else ""


def _holds_textures(kind: str) -> bool:
    """``array<texture2d<float>, 8>``: which one a line takes is not told."""

    return any(_TEXTURE.match(word) for word in re.findall(r"\w+", kind))


def _plain(text: str) -> str:
    return " ".join(text.split())


def _bare(node: Any) -> Any:
    while node.type == "parenthesized_expression" and len(node.named_children) == 1:
        node = node.named_children[0]
    return node


def _find(node: Any, kind: str) -> Iterable[Any]:
    queue = [node]
    while queue:
        here = queue.pop(0)
        if here.type == kind:
            yield here
        queue.extend(here.named_children)


@lru_cache(maxsize=None)
def _asks(name: str) -> bool:
    return name in _ASKS or bool(re.search(r"UNUSED|STATIC_ASSERT", name))


def _accesses(fn: Fn) -> Iterator[Any]:
    """The expressions of a function that go to memory, or may. All of them
    have to be gone through before its silence means anything."""

    words = fn.unit.words
    metal = fn.unit.language == "metal"
    kept = [p for one in _find(fn.body, "declaration") for p in declared(fn.unit, one)]
    far = {
        p.name
        for p in (*fn.params, *kept)
        if p.pointer
        or p.array
        or p.memory
        or re.search(r"\bauto\b", p.type)
        or metal
        and _holds_textures(p.type)
    }
    queue = [part for part in (fn.sets, fn.body) if part is not None]
    while queue:
        node = queue.pop()
        kind = node.type
        if kind in _TYPES:
            continue
        inner = list(node.named_children)
        goes = kind in ("subscript_expression", "ERROR")
        if kind == "pointer_expression":
            goes = words(node).startswith("*")
        elif kind == "field_expression":
            goes = inner[0].type != "this" and any(
                c.type == "->" for c in node.children
            )
        elif kind == "gnu_asm_expression":
            goes = bool(_ASM_MEMORY.search(words(node)))
        elif kind == "call_expression":
            of, listed = inner[0], inner[-1].named_children
            name = _last_name(words(of))
            if _asks(name):
                continue
            goes = name in _KNOWN or bool(_ATOMIC.match(name))
            if metal:
                goes = goes or of.type == "field_expression" and name in _TEXELS
            else:
                goes = goes or bool(_FETCH.match(name))
            for one in listed:
                said = re.match(r"&?\s*(\w+)\b(?!\s*\[)", words(one))
                goes = goes or said is not None and said.group(1) in far
            # ``p->at(i)``: the call is the whole of it, but for what it is on.
            inner = [*of.named_children[:1], *listed]
        if goes:
            yield node
        queue.extend(inner)


# ---------- what a reader is told ----------


def _depth(one: Event, two: Event) -> int:
    """How many calls two events came through together."""

    depth = 0
    for a, b in zip(one.calls, two.calls, strict=False):
        if a is not b:
            break
        depth += 1
    return depth - 1


def _line(event: Event, depth: int) -> int:
    """The line of the function at a depth that an event happened on: its own,
    or that of the call that led to it."""

    within = depth + 1 < len(event.calls)
    return event.calls[depth + 1].line if within else event.line


def _what(reader: Reader, event: Event, depth: int) -> str:
    """What was read or written, in the words of the function at a depth."""

    if depth + 1 >= len(event.calls):
        return event.text
    memory = event.value.memory
    around = [
        (text, value)
        for text, value in event.calls[depth + 1].given
        if value.memory & memory
        and (
            reader.made_from(event.value.key, value.key)
            if memory == {OWN}
            else value.buffers & event.value.buffers
        )
    ]
    exact = [one for one in around if one[1].memory == memory]
    given = [(text, value.key) for text, value in exact or around]
    if len(given) > 1:
        # Two tiles of one buffer: the one this was made from.
        made = [one for one in given if reader.made_from(event.value.key, one[1])]
        given = made or given
    if len({text for text, _ in given}) == 1:
        return given[0][0]
    # A lambda that something else runs is written in this function's words.
    for at in range(len(event.calls) - 1, depth, -1):
        if event.calls[at].fn is event.calls[depth].fn:
            return _what(reader, event, at)
    return ", ".join(sorted(event.value.buffers))


def _repeats(reader: Reader) -> Dict[int, Tuple[Event, int]]:
    """Of the reads of far memory, by their place among the events, those of
    an element touched before: with that event, and the depth both are at.

    The two stand in different loops, or threads wait between them, for else
    a compiler reads once. The first has to have run whenever the second does.
    """

    found: Dict[int, Tuple[Event, int]] = {}
    before: Dict[FrozenSet[str], List[Event]] = {}
    far = frozenset((FAR,))
    for at, event in enumerate(reader.events):
        if event.value.memory != far or event.way == "?":
            continue
        earlier = before.setdefault(event.value.buffers, [])
        if event.way == "in":
            first: Optional[Event] = None
            for other in earlier:
                if _is_again(reader, other, event):
                    # The first read, unless it was written since.
                    if other.way == "out" or first is None:
                        first = other
            if first is not None:
                found[at] = (first, _depth(first, event))
        earlier.append(event)
    return found


def _is_again(reader: Reader, one: Event, two: Event) -> bool:
    shared = frozenset(one.loops) & frozenset(two.loops)
    apart = len(shared) < max(len(one.loops), len(two.loops))
    if not apart and one.waits == two.waits:
        return False
    if not reader.same(one.value.key, two.value.key, shared):
        return False
    return all(
        any(reader.same(asked, other, shared) for other in two.when)
        for asked in one.when
    )


class _Told:
    """One function's lines, gathered from every kernel that runs it."""

    def __init__(self, fn: Fn, language: str):
        self.fn = fn
        self.words = WORDS[language]
        self.kernels: List[str] = []
        #: The kernels that run it by a way that was not followed.
        self.missed: List[str] = []
        #: By line, way and what is moved: each memory, and in which kernels.
        self.moves: Dict[Tuple[int, str, str], Dict[str, Set[str]]] = {}
        #: The same for what stays in the thread's own memory.
        self.nearby: Dict[Tuple[int, str, str], Set[str]] = {}
        self.unread: Set[int] = set()
        self.again: Dict[Tuple[Any, ...], Dict[str, Any]] = {}

    @property
    def listed(self) -> bool:
        """Whether there is something to say of it, if only that it was not
        followed: not of what runs beside the kernels and not in them."""

        return bool(self.moves or self.kernels or self.missed) or self.fn.on_chip

    @property
    def followed(self) -> bool:
        """Whether a line of it that is not told goes to no such memory."""

        return bool(self.kernels) and not self.missed and not self.unread

    def add(self, line: int, what: str, event: Event, kernel: str) -> None:
        if event.way == "?":
            self.unread.add(line)
            return
        moved = self.moves.setdefault((line, event.way, what), {})
        for memory in event.value.memory:
            moved.setdefault(memory, set()).add(kernel)

    def repeat(self, reader: Reader, event: Event, one: Event, depth: int) -> None:
        """Notes a read of what was read or written before, ``depth`` calls
        down, for each function of the change on the way to it."""

        first = {
            "path": one.calls[depth].fn.path,
            "line": _line(one, depth),
            "way": one.way,
            "what": _what(reader, one, depth),
        }
        for at in range(max(depth, event.above), len(event.calls)):
            if event.calls[at].fn != self.fn:
                continue
            line, what = _line(event, at), _what(reader, event, at)
            if (self.fn.path, line) == (first["path"], first["line"]):
                continue
            told = self.again.setdefault(
                (line, what, *first.values()),
                {
                    "line": line,
                    "what": what,
                    "memory": self.words[FAR],
                    "first": first,
                    "kernels": [],
                    "buffers": event.value.buffers,
                },
            )
            if reader.kernel.name not in told["kernels"]:
                told["kernels"].append(reader.kernel.name)

    def repeats(self) -> List[Dict[str, Any]]:
        """One for each line and thing: its last write, else its first read.

        In the order of the lines, and of each line.
        """

        # Every key now, so that each stands where it was first come to.
        kept: Dict[Tuple[int, str], Dict[str, Any]] = {
            (told["line"], told["what"]): {} for told in self.again.values()
        }
        for told in sorted(self.again.values(), key=lambda a: a["first"]["line"]):
            key = (told["line"], told["what"])
            if not kept[key] or told["first"]["way"] == "out":
                kept[key] = told
        return sorted(kept.values(), key=lambda a: a["line"])

    def _named(self) -> int:
        """The line its name is on, below any ``template <...>``."""

        text = self.fn.unit.bare.split("\n")[self.fn.start - 1 : self.fn.end]
        name = re.compile(rf"\b{re.escape(self.fn.name)}\b")
        found = (at for at, line in enumerate(text) if name.search(line))
        return self.fn.start + next(found, 0)

    def json(self) -> Dict[str, Any]:
        order = [OWN, NEAR, CONSTANT, FAR]
        lines: Dict[int, List[Dict[str, Any]]] = {}
        for (line, way, what), moved in self.moves.items():
            there = [one for one in order if one in moved]
            told: Dict[str, Any] = {
                "way": way,
                "what": what,
                "memory": [self.words[one] for one in there],
            }
            if len({frozenset(names) for names in moved.values()}) > 1:
                told["in"] = {self.words[one]: sorted(moved[one]) for one in there}
            lines.setdefault(line, []).append(told)
        listed = [
            {"line": line, "moves": moves} for line, moves in sorted(lines.items())
        ]
        cut = set(sorted(lines)[MAX_LISTED:])
        return {
            "name": self.fn.name,
            "path": self.fn.path,
            "line": self._named(),
            "end": self.fn.end,
            "kernels": self.kernels,
            "missed": self.missed,
            "followed": self.followed and not cut,
            "memories": [self.words[one] for one in order[1:]],
            "lines": listed[:MAX_LISTED],
            "again": [
                {key: part for key, part in told.items() if key != "buffers"}
                for told in self.repeats()
            ],
            "unread": sorted(self.unread | cut),
        }


def before_edits(text: str, hunks: List[Mapping[str, Any]]) -> Optional[str]:
    """What a file was before these edits, or None where they do not fit it."""

    lines = text.split("\n")
    placed = []
    for hunk in hunks:
        said = re.search(r"\+(\d+)(?:,(\d+))?", str(hunk.get("header") or ""))
        if said is None:
            return None
        written = [one for one in hunk.get("lines") or [] if not one.startswith("\\")]
        now = [one[1:] for one in written if not one.startswith("-")]
        was = [one[1:] for one in written if not one.startswith("+")]
        start = int(said.group(1)) - (1 if now else 0)
        placed.append((start, now, was))
    for start, now, was in sorted(placed, key=lambda one: one[0], reverse=True):
        if [one.rstrip("\r") for one in lines[start : start + len(now)]] != [
            one.rstrip("\r") for one in now
        ]:
            return None
        lines[start : start + len(now)] = was
    return "\n".join(lines)


def _taken_out(hunks: List[Mapping[str, Any]]) -> Tuple[Dict[int, int], List[int]]:
    """The lines a file's hunks took out, by where they stand in the file
    without these edits, each with the number its hunk gives it; and all the
    lines the hunks touched. The two numbers differ below what someone else
    changed in the file."""

    out: Dict[int, int] = {}
    touched: Set[int] = set()
    more = 0  # lines the hunks above added
    placed = []
    for hunk in hunks:
        said = re.search(r"-(\d+)(?:,(\d+))? \+(\d+)", str(hunk.get("header") or ""))
        if said is not None:
            placed.append((int(said.group(3)), int(said.group(1)), hunk))
    for now, was, hunk in sorted(placed, key=lambda one: one[:2]):
        lines = hunk.get("lines") or []
        # A side with no line at all is numbered by the line above it.
        at = now + all(line.startswith(("-", "\\")) for line in lines) - more
        was += all(line.startswith(("+", "\\")) for line in lines)
        for line in lines:
            if line.startswith(("-", "+")):
                touched.add(max(1, at))
            if line.startswith("-"):
                out[at] = was
            if line.startswith("+"):
                more += 1
            elif not line.startswith("\\"):
                more -= line.startswith("-")
                at, was = at + 1, was + 1
    return out, sorted(touched)


def _side(
    source: _Source,
    lines: Mapping[str, List[int]],
    reached: Mapping[str, Any],
    parser: Any,
) -> Tuple[List[_Told], bool]:
    """What the functions that hold these lines move, in the kernels that were
    found to run them."""

    library = Library(source, parser)
    told: Dict[Fn, _Told] = {}
    whole = True
    for path in sorted(lines):
        if path not in source.tracked and path not in source.texts:
            continue
        language = library.language(path)
        for line in lines[path]:
            fn = library.at(path, line, language)
            if fn is not None and len(told) < MAX_CHANGED:
                told.setdefault(fn, _Told(fn, language))
            whole = whole and (fn is None or fn in told)
    heard: Set[Tuple[Fn, int]] = set()
    entered: Set[Tuple[Fn, str, str]] = set()
    for kernel in reached["kernels"]:
        path, name = str(kernel["path"]), str(kernel["name"])
        language = library.language(path)
        fns = (
            [fn for fn in library.unit(path, language).functions if fn.name == name]
            if time.monotonic() < source.until
            else []
        )
        whole = whole and bool(fns)
        if fns:
            fn = min(fns, key=lambda one: abs(one.start - int(kernel["line"])))
            reader = Reader(library, fn, language, source.until, told)
            reader.run()
            whole = whole and reader.whole
            if reader.whole:  # else what is left of it may run them again
                entered |= {(one, path, name) for one in reader.entered if one in told}
            heard |= _gather(reader, told)
    for one in reached["edited"]:
        for fn, here in told.items():
            if (fn.path, fn.name) == (one["path"], one["name"]):
                here.missed = _missed(one, {way[1:] for way in entered if way[0] == fn})
    for fn, here in told.items():
        for key, names in here.nearby.items():
            if key in here.moves:
                here.moves[key][OWN] = names
        if not here.kernels:
            # Nothing was followed to it: it says what it says itself.
            reader = Reader(library, fn, library.language(fn.path), source.until)
            reader.unbound()
            whole = whole and reader.whole
            heard |= _gather(reader, told, called=False)
        said = fn.unit.text.decode().split("\n")
        here.unread.update(
            at
            for at in fn.unit.left_out
            if fn.start <= at <= fn.end and _MAY.search(said[at - 1].split("//")[0])
        )
        # What goes to memory, or may, and was not come to at all: a limit cut
        # the reading short, or nothing was seen to run the lambda it is in.
        here.unread.update(
            node.start_point[0] + 1
            for node in _accesses(fn)
            if (fn, node.id) not in heard
        )
    return list(told.values()), whole


def _missed(edited: Mapping[str, Any], read: Iterable[Tuple[str, str]]) -> List[str]:
    """The kernels that run a function, but for those it was read in."""

    done = set(read)
    ways = [(str(one["path"]), str(one["name"])) for one in edited["kernels"]]
    return list(dict.fromkeys(way[1] for way in ways if way not in done))


def _gather(
    reader: Reader, told: Dict[Fn, _Told], called: bool = True
) -> Set[Tuple[Fn, int]]:
    """Gives each function what one kernel was seen to move in it, and gives
    back which of their expressions it went through."""

    name = reader.kernel.name
    repeats = _repeats(reader)
    mine = told if called else {reader.kernel: told[reader.kernel]}
    for fn in reader.entered & mine.keys() if called else ():
        name in mine[fn].kernels or mine[fn].kernels.append(name)
    for at, event in enumerate(reader.events):
        for depth, call in enumerate(event.calls):
            if call.fn in mine and depth >= event.above:
                what = _what(reader, event, depth)
                mine[call.fn].add(_line(event, depth), what, event, name)
        for fn in {call.fn for call in event.calls} if at in repeats else ():
            if fn in mine:
                mine[fn].repeat(reader, event, *repeats[at])
    for fn, keys in reader.nearby.items():
        for key in keys:
            mine[fn].nearby.setdefault(key, set()).add(name)
    return {(fn, node) for fn, node, _ in reader.heard if fn in mine}


def _others(
    library: Library, told: Iterable[_Told], reached: Mapping[str, Any]
) -> List[Dict[str, Any]]:
    """What the change edited and a kernel runs, but was not gone into at all: a
    macro, or more functions than are read. It says that nothing is known."""

    known = {(one.fn.path, one.fn.name) for one in told}
    found = []
    for one in reached["edited"]:
        if (one["path"], one["name"]) in known:
            continue
        words = WORDS[library.language(str(one["path"]))]
        found.append(
            {
                **{key: one[key] for key in ("name", "path", "line")},
                "end": one["line"],
                "kernels": [],
                "missed": _missed(one, ()),
                "followed": False,
                "memories": [words[NEAR], words[CONSTANT], words[FAR]],
                **{"lines": [], "again": [], "unread": []},
            }
        )
    return found


def _compared(now: Iterable[_Told], was: Iterable[_Told]) -> List[Dict[str, Any]]:
    """Marks the repeats that are new with the change, and lists those that are
    gone with it. One that is only worded another way is neither."""

    gone: List[Dict[str, Any]] = []
    before = list(was)
    for here in now:
        same = [
            one
            for one in before
            if (one.fn.path, one.fn.owner, one.fn.name)
            == (here.fn.path, here.fn.owner, here.fn.name)
        ]
        if not same:
            continue
        old = min(same, key=lambda one: abs(one.fn.start - here.fn.start))
        before.remove(old)
        left, new = old.repeats(), []
        for told in here.repeats():
            twin = _twin(told, left, "what")
            if twin is None:
                new.append(told)
            else:
                left.remove(twin)
        for told in new:
            twin = _twin(told, left, "buffers")
            if twin is None:
                told["new"] = True
            else:
                left.remove(twin)
        # A repeat may only be out of sight, on a line that cannot be followed.
        if len(here.unread) <= len(old.unread) and not here.missed:
            gone += [
                {
                    "name": here.fn.name,
                    "path": here.fn.path,
                    "line": here._named(),
                    "what": told["what"],
                    "memory": told["memory"],
                    "way": told["first"]["way"],
                }
                for told in left
            ]
    return gone


def _twin(
    told: Mapping[str, Any], among: List[Dict[str, Any]], by: str
) -> Optional[Dict[str, Any]]:
    return next(
        (
            one
            for one in among
            if one[by] == told[by] and one["first"]["way"] == told["first"]["way"]
        ),
        None,
    )


def data_path(
    root: Path,
    hunks: Iterable[Mapping[str, Any]],
    graph: Optional[Callable[[], Optional[Uses]]] = None,
    reached: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Which memory each line of the functions a change edited goes to.

    ``{"functions", "before", "gone", "edited_since", "whole"}``; ``whole`` is
    false when a limit was met before every kernel was read. Of each function:

    - ``name``, ``path``, ``line``, ``end``, and ``kernels``, the names of
      those that were read and run it;
    - ``missed``: the names of kernels that run it by a way that was not
      followed. Where all of them are, or nothing was seen to run it, it is told
      only as far as it names the memory itself;
    - ``followed``: whether every line that goes to memory is told. Where it is
      not, a line without a move may be one that was not followed;
    - ``memories``: the words its language has for them, nearest first;
    - ``lines``: ``{"line", "moves"}``, where a move has a ``way`` (``in`` is
      read, ``out`` is written), ``what`` as the line writes it, and
      ``memory``. More than one memory means it is one or the other, by who
      calls the function; ``in`` lists the kernels of each where they differ;
    - ``again``: the reads of far memory that go to an element that was read or
      written before, ``first``. ``new`` when it was not so before the change;
    - ``unread``: lines that go to memory, or may, in a way that was not followed
      to the end.

    A function that no kernel was seen to run is listed where it is written for
    the chip. ``reached`` is what ``kernels`` found of the same hunks, where that
    is known.
    ``before`` holds, by path, the lines the change took out, ``unread`` those
    that were not followed, and ``gone`` the repeated reads that went with them.
    ``edited_since`` names the files that no longer read as the hunks say: the
    lines are those of the file as it is now, not of the hunks.
    """

    edits: Dict[str, List[Mapping[str, Any]]] = {}
    for hunk in hunks:
        if str(hunk["path"]).endswith(SOURCES):
            edits.setdefault(str(hunk["path"]), []).append(hunk)
    nothing: Dict[str, Any] = {
        "functions": [],
        "before": {},
        "gone": [],
        "edited_since": [],
        "whole": True,
    }
    if not edits:
        return nothing
    if reached is None:
        reached = kernels(root, [h for some in edits.values() for h in some], graph)
    source = _Source(Path(root), None, time.monotonic() + MAX_SECONDS)
    if not source.has_kernels():
        return nothing
    parser = _parser()
    lines = {
        path: sorted({line for hunk in some for line in changed_lines(hunk)})
        for path, some in edits.items()
    }
    now, whole = _side(source, lines, reached, parser)

    texts = {
        path: before_edits(source.file(path).text, some) for path, some in edits.items()
    }
    before: Dict[str, List[Dict[str, Any]]] = {}
    gone: List[Dict[str, Any]] = []
    if now and all(text is not None for text in texts.values()):
        taken = {path: _taken_out(some) for path, some in edits.items()}
        old = _Source(
            Path(root),
            None,
            time.monotonic() + MAX_SECONDS,
            {path: text for path, text in texts.items() if text is not None},
        )
        touched = {path: lines for path, (_, lines) in taken.items()}
        was, all_of_it = _side(old, touched, reached, parser)
        for told in was:
            out = taken[told.fn.path][0]
            if not told.listed:
                continue
            here = {one["line"]: one for one in told.json()["lines"]}
            for line in sorted((here.keys() | told.unread) & out.keys()):
                one = {**here.get(line, {"moves": []}), "line": out[line]}
                if line in told.unread:
                    one["unread"] = True
                before.setdefault(told.fn.path, []).append(one)
        if whole and all_of_it:
            gone = _compared(now, was)
    functions = [told.json() for told in now if told.listed]
    functions += _others(Library(source, parser), now, reached)
    return {
        "functions": functions,
        "before": {path: some for path, some in before.items() if some},
        "gone": gone,
        "edited_since": [path for path, text in texts.items() if text is None],
        "whole": whole and reached["whole"],
    }


def _parser() -> Any:
    from tree_sitter import Parser

    from ..grammars import get_language

    return Parser(get_language("cpp"))
