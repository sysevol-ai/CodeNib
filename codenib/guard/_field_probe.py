# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Standalone, call-scoped CPython observer for one opt-in diagnostic rerun."""

from __future__ import annotations

import dis
import os
import sys
import weakref
from contextlib import contextmanager
from pathlib import Path

_OPCODE_LIMIT = 500_000
_ENTRY_LIMIT = 4096


def _operations(code, fields):
    """Accept only an uninterrupted direct load of a local receiver."""
    previous = None
    result = {}
    for op in dis.get_instructions(code):
        if (
            op.opname in ("STORE_ATTR", "LOAD_ATTR", "DELETE_ATTR")
            and op.argval in fields
        ):
            if (
                previous
                and previous.opname
                in ("LOAD_FAST", "LOAD_FAST_CHECK", "LOAD_FAST_BORROW")
                and not op.is_jump_target
            ):
                result[op.offset] = (op.opname, op.argval, previous.argval)
        previous = op
    return result


class FieldTrace:
    """Keep weak identities in this process and export only field names and locations."""

    def __init__(self, plan):
        self.root = str(Path.cwd()) + os.sep
        self.error = tuple(plan["error"])
        self.writes = {tuple(site) for site in plan["writes"]}
        self.fields = {field for _, _, field in self.writes}
        self.live = {}
        self.cache = {}
        self.links = []
        self.failure = None
        self.skipped = None
        self.remaining = _OPCODE_LIMIT
        self.unsupported = False

    def _failure(self, frame, exc):
        # Freeze at the raise. Reads during cleanup cannot explain this exception.
        obj = frame.f_locals.get("self")
        if obj is None:
            return
        self.failure = id(exc)
        self.links = []
        for field in sorted(self.fields):
            seen = self.live.get((id(obj), field))
            if seen and seen[0]() is obj and seen[2]:
                self.links.append(
                    dict(field=field, write=seen[1], read=seen[2], error=self.error)
                )

    def _call(self, frame, event, _arg):
        if event != "call" or self.skipped:
            return
        code = frame.f_code
        src = code.co_filename
        if not src.startswith(self.root):
            return
        path = src[len(self.root) :].replace(os.sep, "/")
        if ".." in path.split("/"):
            return
        if code not in self.cache:
            if path != self.error[0] and self.fields.isdisjoint(code.co_names):
                return
            if len(self.cache) >= _ENTRY_LIMIT:
                self.skipped = "trace_limit"
                return
            self.cache[code] = (
                _operations(code, self.fields)
                if self.fields.intersection(code.co_names)
                else {}
            )
        ops = self.cache[code]
        if not ops and path != self.error[0]:
            return
        pending = None

        def local(f, kind, arg):
            nonlocal pending
            if self.skipped:
                return
            if kind == "exception":
                pending = None
                if (path, f.f_lineno) == self.error:
                    self._failure(f, arg[1])
                return local
            if kind != "opcode":
                return local
            self.remaining -= 1
            if self.remaining < 0 or len(self.live) > _ENTRY_LIMIT:
                self.skipped = "trace_limit"
                return
            # Opcode events precede execution. Commit a read or write only
            # after the next instruction, never across an exception.
            if pending:
                key, entry = pending
                self.live[key] = entry
                pending = None
            op = ops.get(f.f_lasti)
            if op:
                action, field, name = op
                obj = f.f_locals.get(name)
                key = (id(obj), field)
                line = f.f_lineno
                if action == "LOAD_ATTR":
                    entry = self.live.get(key)
                    if entry and entry[0]() is obj:
                        pending = key, (entry[0], entry[1], (path, line))
                else:
                    self.live.pop(key, None)
                    if action == "STORE_ATTR" and (path, line, field) in self.writes:
                        try:
                            ref = weakref.ref(obj)
                        except TypeError:
                            self.unsupported = True
                            return local
                        pending = key, (ref, (path, line), None)
            return local

        # CPython 3.13 needs a local callback before it enables opcodes
        # on this frame. Returning the callback alone can lose all loads.
        frame.f_trace = local
        frame.f_trace_lines = False
        frame.f_trace_opcodes = bool(ops)
        return local

    @contextmanager
    def watch(self):
        if sys.implementation.name != "cpython" or sys.gettrace() is not None:
            self.skipped = "tracing_unavailable"
            yield
            return
        hook = self._call
        # Some CPython versions enable opcode events only when an active
        # frame already requests them at installation.
        previous = sys._getframe().f_trace_opcodes
        sys._getframe().f_trace_opcodes = True
        try:
            sys.settrace(hook)
            yield
        finally:
            sys._getframe().f_trace_opcodes = previous
            if sys.gettrace() is hook:
                sys.settrace(None)
            else:
                self.skipped = "tracer_changed"
            self.live.clear()
            self.cache.clear()

    def result(self, excinfo):
        if self.skipped:
            return {"skipped": self.skipped}
        if self.remaining == _OPCODE_LIMIT:
            return {"skipped": "no_opcode_events"}
        if excinfo and id(excinfo[1]) == self.failure and self.links:
            return {"links": self.links}
        if self.unsupported:
            return {"skipped": "no_weak_reference"}
        return {"links": []}
