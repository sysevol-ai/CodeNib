# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A file's outline: its types and functions, in order, as an editor lists them.

Chunkers cut a file into pieces to search and so leave out what makes no
piece of its own (a function inside a function, an interface, a constant).
An outline is for a person to read and jump through: one parse of the text,
with no index, so it also serves a file just edited and not saved.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from typing import Callable, Dict, List, Optional, Tuple

from ..code_chunking.base import BaseCodeChunker
from ..languages import extension_to_language_map
from ..log_utils import get_logger

logger = get_logger(__name__)

#: A longer text than this is not parsed for an outline.
MAX_OUTLINE_BYTES = 2_000_000
#: What stands before a name is shown to this length, its end kept: the end
#: says what the thing is ("... void"), the start only how it is stored.
MAX_HEAD = 60


@dataclass(frozen=True)
class OutlineItem:
    """One type, function or constant of a file."""

    #: What stands before the name in the source: "async def", "pub fn".
    head: str
    name: str
    #: "type", "function" or "value".
    kind: str
    #: How many listed items it is inside.
    depth: int
    #: The line its name is on, and the last line it covers; both from one.
    line: int
    end_line: int

    def as_dict(self) -> Dict[str, int | str]:
        return asdict(self)


#: A rule answers ``(name, kind, head)`` for a node, or None to leave it out
#: of the list. The name is a node or its text; the head is its text, or the
#: node from whose start the source is read up to the name.
_Found = Optional[Tuple[object, str, object]]
_Rule = Callable[[object, bool], _Found]


def _named(kind: str) -> _Rule:
    """The node's own ``name`` field."""

    def rule(node, _inside) -> _Found:
        name = node.child_by_field_name("name")
        return None if name is None else (name, kind, node)

    return rule


_TYPE = _named("type")
_FUNCTION = _named("function")


def _text(node) -> str:
    return node.text.decode("utf-8", errors="replace")


# --- JavaScript and TypeScript ---------------------------------------------

_JS_FUNCTIONS = {
    "arrow_function",
    "function_expression",
    "function",
    "generator_function",
}


def _js_variable(node, inside) -> _Found:
    """``const f = () => {}`` anywhere; any other constant at the top only."""

    name = node.child_by_field_name("name")
    if name is None or name.type != "identifier":
        return None
    value = node.child_by_field_name("value")
    is_function = value is not None and value.type in _JS_FUNCTIONS
    if inside and not is_function:
        return None
    return name, "function" if is_function else "value", node.parent or node


def _js_field(node, _inside) -> _Found:
    value = node.child_by_field_name("value")
    name = node.child_by_field_name("name")
    if name is None or value is None or value.type not in _JS_FUNCTIONS:
        return None
    return name, "function", node


def _js_assignment(node, _inside) -> _Found:
    """``exports.f = function () {}``."""

    left = node.child_by_field_name("left")
    right = node.child_by_field_name("right")
    if left is None or right is None or right.type not in _JS_FUNCTIONS:
        return None
    return (left, "function", node) if left.type == "member_expression" else None


_JS: Dict[str, _Rule] = {
    "function_declaration": _FUNCTION,
    "generator_function_declaration": _FUNCTION,
    "class_declaration": _TYPE,
    "abstract_class_declaration": _TYPE,
    "interface_declaration": _TYPE,
    "type_alias_declaration": _TYPE,
    "enum_declaration": _TYPE,
    "internal_module": _TYPE,
    "module": _TYPE,
    "method_definition": _FUNCTION,
    "abstract_method_signature": _FUNCTION,
    "public_field_definition": _js_field,
    "variable_declarator": _js_variable,
    "assignment_expression": _js_assignment,
}


# --- Rust --------------------------------------------------------------------


def _rust_impl(node, _inside) -> _Found:
    """``impl Trait for Type``: all of that is its name."""

    kind = node.child_by_field_name("type")
    if kind is None:
        return None
    trait = node.child_by_field_name("trait")
    of = "" if trait is None else f"{_text(trait)} for "
    return of + _text(kind), "type", "impl"


def _rust_module(node, inside) -> _Found:
    """A module written here; ``mod name;`` only names another file."""

    if node.child_by_field_name("body") is None:
        return None
    return _TYPE(node, inside)


def _outside(rule: _Rule) -> _Rule:
    """The rule, for what is not inside a function."""

    return lambda node, inside: None if inside else rule(node, inside)


_RUST: Dict[str, _Rule] = {
    "function_item": _FUNCTION,
    "function_signature_item": _FUNCTION,
    "macro_definition": _FUNCTION,
    "struct_item": _TYPE,
    "enum_item": _TYPE,
    "union_item": _TYPE,
    "trait_item": _TYPE,
    "type_item": _outside(_TYPE),
    "mod_item": _rust_module,
    "impl_item": _rust_impl,
    "const_item": _outside(_named("value")),
    "static_item": _outside(_named("value")),
}


# --- C and C++ ---------------------------------------------------------------


def _cpp_function_name(node):
    """The name a function's declarator holds, under pointers and references."""

    at = node.child_by_field_name("declarator")
    for _ in range(12):
        if at is None:
            return None
        if at.type == "function_declarator":
            name = at.child_by_field_name("declarator")
            # A parenthesized name is a pointer to a function, not a function.
            if name is None or name.type == "parenthesized_declarator":
                return None
            return name
        at = at.child_by_field_name("declarator") or next(
            (c for c in at.named_children if c.type.endswith("declarator")), None
        )
    return None


def _cpp_function(node, _inside) -> _Found:
    name = _cpp_function_name(node)
    return None if name is None else (name, "function", node)


def _cpp_type(node, _inside) -> _Found:
    """A type with a body: without one it only names the type in passing."""

    name = node.child_by_field_name("name")
    if name is None or node.child_by_field_name("body") is None:
        return None
    return name, "type", node


def _cpp_typedef(node, _inside) -> _Found:
    """``typedef struct { ... } Name;``, whose struct has no name itself."""

    kind = node.child_by_field_name("type")
    name = node.child_by_field_name("declarator")
    if (
        kind is None
        or name is None
        or kind.child_by_field_name("body") is None
        or kind.child_by_field_name("name") is not None
    ):
        return None
    return name, "type", f"typedef {_text(kind).split()[0]}"


_CPP: Dict[str, _Rule] = {
    "namespace_definition": _TYPE,
    "class_specifier": _cpp_type,
    "struct_specifier": _cpp_type,
    "union_specifier": _cpp_type,
    "enum_specifier": _cpp_type,
    "type_definition": _cpp_typedef,
    "function_definition": _cpp_function,
    # A declaration inside a function that looks like one of a function is
    # nearly always a variable: ``Lock guard(mutex);``.
    "declaration": _outside(_cpp_function),
    "field_declaration": _outside(_cpp_function),
    "preproc_function_def": _FUNCTION,
}


# --- Go, Lua, Kotlin, Swift ---------------------------------------------------


def _go_type(node, _inside) -> _Found:
    name = node.child_by_field_name("name")
    return None if name is None else (name, "type", "type")


def _lua_assignment(node, _inside) -> _Found:
    """``M.f = function () end``, one name to one function."""

    names = next((c for c in node.named_children if c.type == "variable_list"), None)
    values = next((c for c in node.named_children if c.type == "expression_list"), None)
    if names is None or values is None:
        return None
    if len(names.named_children) != 1 or len(values.named_children) != 1:
        return None
    if values.named_children[0].type != "function_definition":
        return None
    parent = node.parent
    start = parent if parent and parent.type == "variable_declaration" else node
    return names.named_children[0], "function", start


def _kotlin(kind: str, name_type: str) -> _Rule:
    """Kotlin's grammar names no fields: the name is the first child of a type."""

    def rule(node, _inside) -> _Found:
        for child in node.named_children:
            if child.type == name_type:
                return child, kind, node
        return None

    return rule


def _literal(name: str, kind: str = "function") -> _Rule:
    """A thing the language names by a keyword: ``init``, ``companion object``."""

    return lambda node, _inside: (name, kind, "")


#: Each language's listed nodes, by the grammar that parses it.
_RULES: Dict[str, Dict[str, _Rule]] = {
    "python": {"class_definition": _TYPE, "function_definition": _FUNCTION},
    "typescript": _JS,
    "tsx": _JS,
    "rust": _RUST,
    "cpp": _CPP,
    "go": {
        "function_declaration": _FUNCTION,
        "method_declaration": _FUNCTION,
        "type_spec": _outside(_go_type),
        "type_alias": _outside(_go_type),
    },
    "java": {
        "class_declaration": _TYPE,
        "interface_declaration": _TYPE,
        "enum_declaration": _TYPE,
        "record_declaration": _TYPE,
        "annotation_type_declaration": _TYPE,
        "method_declaration": _FUNCTION,
        "constructor_declaration": _FUNCTION,
    },
    "csharp": {
        "namespace_declaration": _TYPE,
        "class_declaration": _TYPE,
        "interface_declaration": _TYPE,
        "struct_declaration": _TYPE,
        "enum_declaration": _TYPE,
        "record_declaration": _TYPE,
        "method_declaration": _FUNCTION,
        "constructor_declaration": _FUNCTION,
        "local_function_statement": _FUNCTION,
    },
    "kotlin": {
        "class_declaration": _kotlin("type", "type_identifier"),
        "object_declaration": _kotlin("type", "type_identifier"),
        "type_alias": _kotlin("type", "type_identifier"),
        "function_declaration": _kotlin("function", "simple_identifier"),
        "secondary_constructor": _literal("constructor"),
        "companion_object": _literal("companion object", "type"),
    },
    "swift": {
        "class_declaration": _TYPE,
        "protocol_declaration": _TYPE,
        "function_declaration": _FUNCTION,
        "protocol_function_declaration": _FUNCTION,
        "init_declaration": _literal("init"),
        "deinit_declaration": _literal("deinit"),
    },
    "scala": {
        "object_definition": _TYPE,
        "class_definition": _TYPE,
        "trait_definition": _TYPE,
        "enum_definition": _TYPE,
        "function_definition": _FUNCTION,
        "function_declaration": _FUNCTION,
    },
    "ruby": {
        "module": _TYPE,
        "class": _TYPE,
        "method": _FUNCTION,
        "singleton_method": _FUNCTION,
    },
    "lua": {
        "function_declaration": _FUNCTION,
        "assignment_statement": _lua_assignment,
    },
    "php": {
        "class_declaration": _TYPE,
        "interface_declaration": _TYPE,
        "trait_declaration": _TYPE,
        "enum_declaration": _TYPE,
        "method_declaration": _FUNCTION,
        "function_definition": _FUNCTION,
    },
}

#: Left out of what stands before a name: marks on a thing, not what it is.
_NOT_HEAD = {
    "annotation",
    "marker_annotation",
    "attribute_list",
    "attribute_item",
    "attribute",
    "decorator",
    "comment",
    "block_comment",
    "line_comment",
    "multiline_comment",
}


def outline_language(path: str) -> Optional[str]:
    """The grammar a file's outline is read with, if it has one."""

    ext = os.path.splitext(path)[1].lower()
    # TypeScript's grammar reads JavaScript too, but not the tags of JSX.
    if ext in (".tsx", ".jsx", ".js", ".mjs"):
        return "tsx"
    language = extension_to_language_map("chunker").get(ext)
    return language if language in _RULES else None


def file_outline(path: str, text: str) -> Optional[List[OutlineItem]]:
    """The types and functions of a file, in order; None when its language
    is not one read here, or its grammar cannot be loaded."""

    language = outline_language(path)
    if language is None:
        return None
    source = text.encode("utf-8", errors="replace")
    if len(source) > MAX_OUTLINE_BYTES:
        return None
    parser = None
    # Grammars are fetched when first used: without the one for JSX, the one
    # the index already uses still reads most of the file.
    for name in (language, "typescript") if language == "tsx" else (language,):
        try:
            loaded = BaseCodeChunker._get_tree_sitter_language(name)
            parser = BaseCodeChunker._create_parser(loaded)
            break
        except Exception as exc:  # noqa: BLE001 - the pack raises many kinds
            logger.warning("No %s grammar for an outline: %s", name, exc)
    if parser is None:
        return None
    return _items(parser.parse(source).root_node, source, _RULES[language])


def _items(root, source: bytes, rules: Dict[str, _Rule]) -> List[OutlineItem]:
    items: List[OutlineItem] = []
    # Walked with a list, not by recursion: generated code nests deeper than
    # Python calls can.
    waiting = [(root, 0, False)]
    while waiting:
        node, depth, inside = waiting.pop()
        rule = rules.get(node.type)
        found = rule(node, inside) if rule is not None and node.is_named else None
        if found is not None:
            item = _item(node, found, source, depth)
            items.append(item)
            depth += 1
            inside = inside or item.kind == "function"
        inside = inside or node.type in _JS_FUNCTIONS
        if node.child_count:
            waiting.extend((c, depth, inside) for c in reversed(node.children))
    return items


def _item(node, found, source: bytes, depth: int) -> OutlineItem:
    name, kind, head = found
    at = node if isinstance(name, str) else name
    if not isinstance(head, str):
        head = _head(head, at.start_byte, source)
    text = name if isinstance(name, str) else _text(name)
    line = at.start_point[0] + 1
    end = node.end_point[0] + 1
    if node.end_point[1] == 0 and end > line:
        end -= 1
    return OutlineItem(
        head=head,
        name=" ".join(text.split()),
        kind=kind,
        depth=depth,
        line=line,
        end_line=max(line, end),
    )


def _head(start, stop: int, source: bytes) -> str:
    """The source from a node's start to its name, on one line, without
    annotations and comments."""

    marks: List[Tuple[int, int]] = []
    waiting = [start]
    while waiting:
        node = waiting.pop()
        for child in node.children:
            if child.start_byte >= stop:
                continue
            if child.type in _NOT_HEAD:
                marks.append((child.start_byte, child.end_byte))
            elif child.end_byte <= stop:
                waiting.append(child)
    at, parts = start.start_byte, []
    for a, b in sorted(marks):
        parts.append(source[at : max(at, a)])
        at = max(at, b)
    parts.append(source[at : max(at, stop)])
    head = " ".join(b" ".join(parts).decode("utf-8", errors="replace").split())
    if len(head) <= MAX_HEAD:
        return head
    return "… " + head[-MAX_HEAD:].split(" ", 1)[-1]
