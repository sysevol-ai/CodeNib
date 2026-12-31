# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Runs one library in a process of its own, and writes down what it did.

``python worker.py ORDER.json``. A kernel that crashes, hangs or writes past
its buffers takes this process with it and nothing else.

Before every timed run the inputs are put back, one of two sets, and every
output is filled with rubbish. After one of the runs, which one the kernel
cannot know, the outputs are read: a version that remembers an answer, does
nothing, or is right only when nobody times it is found out here.
"""

from __future__ import annotations

import ctypes
import importlib.util
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import numpy as np


def _at(text: Any, sizes: Dict[str, int]) -> int:
    # Checked by ``launch`` to be arithmetic on the sizes.
    return int(eval(str(text).replace("//", "/").replace("/", "//"), {}, dict(sizes)))


def one(arg: Dict[str, Any], sizes: Dict[str, int], rng: Any, root: str) -> Any:
    """What one input holds."""

    kind = np.dtype(arg["dtype"])
    count = _at(arg["count"], sizes)
    fill = arg["fill"]
    if "file" in fill:
        path = Path(root) / str(fill["file"])
        got = np.load(path) if path.suffix == ".npy" else np.fromfile(path, kind)
        if not np.can_cast(got.dtype, kind, "same_kind"):
            raise ValueError(
                f"{arg['name']}: {fill['file']} holds {got.dtype}, not {kind}"
            )
        flat = np.ascontiguousarray(got, kind).reshape(-1)
        if flat.size < count:
            raise ValueError(f"{arg['name']}: {fill['file']} holds {flat.size}")
        return flat[:count].copy()
    if "value" in fill:
        return np.full(count, fill["value"], kind)
    if "integers" in fill:
        low, high = (_at(v, sizes) for v in fill["integers"])
        return rng.integers(low, max(high, low + 1), count).astype(kind)
    if "uniform" in fill:
        low, high = fill["uniform"]
        return (rng.random(count, np.float32) * (high - low) + low).astype(kind)
    mean, spread = fill.get("normal", (0, 1))
    return (rng.standard_normal(count, np.float32) * spread + mean).astype(kind)


def inputs(order: Dict[str, Any], seed: int) -> List[Any]:
    """One set of data, in the order of the buffers; None for an output."""

    rng = np.random.default_rng(seed)
    sizes, own = order["sizes"], {}
    if order["inputs"]:
        spec = importlib.util.spec_from_file_location("inputs", order["inputs"])
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        own = module.inputs(dict(sizes), rng)
    made = []
    for arg in order["data"]:
        if arg["role"] in ("out", "scratch"):
            made.append(None)
        elif arg["name"] in own:
            got = np.ascontiguousarray(own[arg["name"]], np.dtype(arg["dtype"]))
            flat, count = got.reshape(-1), _at(arg["count"], sizes)
            if flat.size != count:
                raise ValueError(f"{arg['name']}: {flat.size} given, {count} needed")
            made.append(flat)
        else:
            made.append(one(arg, sizes, rng, order["root"]))
    return made


class Failed(RuntimeError):
    pass


class Kernel:
    #: Why nobody can tell on which lines it is, where the chip says why.
    unsampled = ""

    def __init__(self, order: Dict[str, Any], near: bool = False) -> None:
        self.order, self.data = order, order["data"]
        if order.get("samples"):  # a GPU's kernels are noted as they load
            os.environ["CN_SAMPLES"] = "1"
        self.lib = lib = ctypes.CDLL(order["library"])
        lib.cn_run.restype = lib.cn_touch.restype = ctypes.c_double
        lib.cn_chip.restype = lib.cn_error.restype = ctypes.c_char_p
        lib.cn_places.restype = ctypes.c_char_p
        sizes = list(order["sizes"].values())
        self.bytes = [
            _at(a["count"], order["sizes"]) * np.dtype(a["dtype"]).itemsize
            for a in self.data
        ]
        n = len(self.data)
        # Whole numbers steer (indexes, offsets): only the numbers a kernel
        # computes with may be anything while its time is taken.
        close = [near and a["dtype"].startswith("float") for a in self.data]
        if near and (not any(close) or any(a["picture"] for a in self.data)):
            raise Failed("its data cannot be held close by")
        ok = lib.cn_open(
            n,
            (ctypes.c_size_t * n)(*self.bytes),
            (ctypes.c_ubyte * n)(*close),
            (ctypes.c_long * 32)(*sizes),
        )
        if ok:
            raise Failed(lib.cn_error().decode(errors="replace"))

    def put(self, given: List[Any]) -> None:
        for i, (arg, values) in enumerate(zip(self.data, given, strict=True)):
            bad = 0
            if values is not None:
                bad = self.lib.cn_put(i, values.ctypes.data_as(ctypes.c_void_p))
            elif arg["role"] == "out":
                byte = 0x7F if arg["dtype"].startswith("float") else 0xA5
                bad = self.lib.cn_fill(i, byte)
            if bad:
                raise Failed(self.lib.cn_error().decode(errors="replace"))

    def run(self) -> float:
        ms = self.lib.cn_run()
        if ms < 0:
            raise Failed(self.lib.cn_error().decode(errors="replace"))
        return ms

    def outputs(self) -> Dict[str, Any]:
        got = {}
        for i, arg in enumerate(self.data):
            if arg["role"] in ("out", "inout"):
                into = np.empty(self.bytes[i], np.uint8)
                self.lib.cn_get(i, into.ctypes.data_as(ctypes.c_void_p))
                got[arg["name"]] = into.view(np.dtype(arg["dtype"]))
        return got


def samples(kernel: Kernel, given: List[Any], for_ms: float) -> List[List[int]]:
    """Return addresses inside the library, a list to a sample."""

    lib, depth, most = kernel.lib, 16, 4000
    if lib.cn_sample(1):
        kernel.unsampled = lib.cn_error().decode(errors="replace")
        return []
    spent = 0.0
    while spent < for_ms:
        kernel.put(given)
        spent += kernel.run()
    lib.cn_sample(0)
    room = (ctypes.c_void_p * (most * depth))()
    n = lib.cn_samples(room, most, depth)
    return [[f or 0 for f in room[i * depth : (i + 1) * depth]] for i in range(n)]


def base_of(library: str, symbol: Any) -> int:
    class Info(ctypes.Structure):
        _fields_ = [("file", ctypes.c_char_p), ("base", ctypes.c_void_p)]
        _fields_ += [("name", ctypes.c_char_p), ("at", ctypes.c_void_p)]

    info = Info()
    address = ctypes.cast(symbol, ctypes.c_void_p)
    ctypes.CDLL(None).dladdr(address, ctypes.byref(info))
    return int(info.base or 0)


def work(order: Dict[str, Any]) -> Dict[str, Any]:
    kernel = Kernel(order, near=order.get("near", False))
    sets = [inputs(order, order["seed"]), inputs(order, order["seed"] ^ 0x5DEECE66D)]
    pick = np.random.default_rng(order["seed"] + 1)
    done: Dict[str, Any] = {"chip": kernel.lib.cn_chip().decode(errors="replace")}
    kernel.put(sets[0])
    first = kernel.run()
    if order.get("touch"):
        ways = {"in": 1, "out": 2, "inout": 3, "scratch": 0}
        way = (ctypes.c_ubyte * 32)(*[ways[a["role"]] for a in kernel.data])
        kernel.lib.cn_touch(way)
        done["touch"] = [kernel.lib.cn_touch(way) for _ in range(9)]
    # As many runs as fit the time asked for, 3 at least.
    until = time.monotonic() + order.get("seconds", 0.15)
    look = 1 + int(pick.integers(0, 2))
    done["ms"], k = [], 0
    while k < 3 or (time.monotonic() < until and k < 400):
        kernel.put(sets[k % 2])
        done["ms"].append(kernel.run())
        # The run that is looked at moves on while there is time for more.
        if k == look:
            got = {f"{name}@{k % 2}": v for name, v in kernel.outputs().items()}
            look += 1 + int(pick.integers(0, 4 + k))
        k += 1
    done["first"] = first
    if order.get("both"):  # the answers the others are held against
        got = {}
        for i, given in enumerate(sets):
            kernel.put(given)
            kernel.run()
            got.update({f"{name}@{i}": v for name, v in kernel.outputs().items()})
    if order.get("out"):
        np.savez(order["out"], **got)
    if order.get("samples"):
        done["frames"] = samples(kernel, sets[0], order["samples"])
        done["base"] = base_of(order["library"], kernel.lib.cn_run)
        done["unsampled"] = kernel.unsampled
        done["places"] = kernel.lib.cn_places().decode(errors="replace")
    return done


if __name__ == "__main__":
    asked = json.loads(Path(sys.argv[1]).read_text("utf-8"))
    try:
        answer = work(asked)
    except (Failed, ValueError, MemoryError, OSError, KeyError) as exc:
        answer = {"error": f"{exc}" or exc.__class__.__name__}
    Path(asked["answer"]).write_text(json.dumps(answer), "utf-8")
