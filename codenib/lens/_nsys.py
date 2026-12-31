# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Read Nsight Systems exports without a CUDA context.

Like cuda_kern_exec_trace and nvtx_gpu_proj_trace, join on process AND
correlation ID, then project the submitting thread's API calls, not GPU
timestamps, into NVTX ranges. Keep source rowids and integer ns throughout.
"""
from __future__ import annotations

import re
import sqlite3
import subprocess
from bisect import bisect_left
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

NSYS = "/usr/local/bin/nsys"
KERNEL = "CUPTI_ACTIVITY_KIND_KERNEL"
RUNTIME = "CUPTI_ACTIVITY_KIND_RUNTIME"
COPY = "CUPTI_ACTIVITY_KIND_MEMCPY"
SET = "CUPTI_ACTIVITY_KIND_MEMSET"
ACTIVITY = "start end globalPid deviceId streamId correlationId"
TABLES = {
    "StringIds": "id value",
    "TARGET_INFO_GPU": "id name",
    KERNEL: ACTIVITY
    + " demangledName mangledName launchType gridX gridY gridZ blockX blockY blockZ"
    " registersPerThread staticSharedMemory dynamicSharedMemory graphNodeId",
    RUNTIME: "start end globalTid correlationId nameId",
    "NVTX_EVENTS": "start end eventType globalTid endGlobalTid text textId domainId",
    COPY: ACTIVITY + " bytes copyKind",
    SET: ACTIVITY + " bytes value",
}
PID_MASK = ~0xFFFFFF
AXIS = re.compile(r"(?<![\w.])([A-Za-z_]\w*)\s*=\s*([^\s,;\]\)]+)")


def range_label(text: str) -> tuple[str, dict]:
    point = {}
    for key, raw in AXIS.findall(text):
        value = int(raw) if re.fullmatch(r"[+-]?\d+", raw) else raw
        if isinstance(value, str) and re.fullmatch(r"[+-]?\d+\.\d+", raw):
            value = float(raw)
        if key in point and point[key] != value:
            raise ValueError(f"Conflicting NVTX axis {key!r} in {text!r}")
        point[key] = value
    label = AXIS.sub(" ", text)
    label = re.sub(r"\([ ,;]*\)|\[[ ,;]*\]", " ", label)
    return " ".join(label.strip(" ,;").split()), point


@dataclass
class Trace:
    gpu: dict
    kernels: list[dict]
    ranges: list[dict]
    memory: list[dict]
    version: str | None
    missing: list[str]


def _schema(db, lazy):
    names = {
        r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    version = None
    if "META_DATA_EXPORT" in names:
        row = db.execute(
            "SELECT value FROM META_DATA_EXPORT WHERE name='EXPORT_SCHEMA_VERSION'"
        ).fetchone()
        if row:
            version = row[0]
    missing = []
    for table, columns in TABLES.items():
        if table not in names:
            if lazy and table in ("NVTX_EVENTS", COPY, SET):
                missing.append(table)
                continue
            raise ValueError(
                f"Missing table {table} in nsys export {version}. "
                "Export with --lazy=false, or declare a lazy SQLite input."
            )
        present = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        absent = set(columns.split()) - present
        if absent:
            raise ValueError(
                f"{table} missing columns {sorted(absent)} (nsys {version})"
            )
    return version, missing


def _kernels(db, pid, device):
    # One graph launch can own many kernels. Never duplicate kernel samples
    # by joining another process or two ambiguous API records.
    columns = ", ".join("k." + c for c in TABLES[KERNEL].split())
    sql = f"""
    SELECT k.rowid AS id, {columns}, s.value AS name, m.value AS mangled,
           r.rowid AS api_id,
           r.start AS api_start, r.end AS api_end, r.globalTid AS tid,
           a.value AS api
    FROM {KERNEL} AS k
    LEFT JOIN StringIds AS s ON s.id=k.demangledName
    LEFT JOIN StringIds AS m ON m.id=k.mangledName
    LEFT JOIN {RUNTIME} AS r ON r.correlationId=k.correlationId
      AND k.globalPid=(r.globalTid & 0xFFFFFFFFFF000000)
    LEFT JOIN StringIds AS a ON a.id=r.nameId
    WHERE (? IS NULL OR ((k.globalPid >> 24) & 0xffffff)=?)
      AND (? IS NULL OR k.deviceId=?)
    ORDER BY coalesce(r.start,k.start), k.start, k.rowid
    """
    seen = set()
    rows = []
    for item in db.execute(sql, (pid, pid, device, device)):
        row = dict(item)
        for column in TABLES[KERNEL].split():
            if column not in ("graphNodeId", "mangledName") and row[column] is None:
                raise ValueError(f"Missing {KERNEL}.{column} at row {row['id']}")
        key = row["id"]
        if key in seen:
            raise ValueError(f"Ambiguous runtime correlation for {KERNEL} row {key}")
        seen.add(key)
        if not row["name"] or row["end"] <= row["start"]:
            raise ValueError(f"Invalid name or interval in {KERNEL} row {key}")
        if row["api_id"] is not None:
            if not row["api"] or row["api_end"] < row["api_start"]:
                raise ValueError(f"Invalid {RUNTIME} row {row['api_id']}")
            row["api_ns"] = row["api_end"] - row["api_start"]
        # ENUM_CUDA_KERNEL_LAUNCH_TYPE is per node even for graph replays.
        kind = row["launchType"]
        if kind not in (0, 1, 2, 3):
            raise ValueError(f"Unknown CUDA launchType {kind} at row {key}")
        row["cooperative"] = None if kind == 0 else kind in (2, 3)
        del row["demangledName"], row["mangledName"]
        for dim in ("grid", "block"):
            row[dim] = [row.pop(dim + d) for d in "XYZ"]
        if min(row["grid"] + row["block"]) <= 0:
            raise ValueError(f"Invalid launch dimensions at kernel row {key}")
        api = row["api"] or ""
        row["graph"] = bool(row["graphNodeId"]) or "GraphLaunch" in api
        rows.append(row)
    if not rows:
        raise ValueError(f"No {KERNEL} rows for selected process/device")
    if len({(r["globalPid"], r["deviceId"]) for r in rows}) != 1:
        raise ValueError("Multiple CUDA processes or devices. Specify pid and device")
    return rows


def _ranges(db, kernels, memory):
    by_tid = defaultdict(list)
    transfers = defaultdict(list)
    for m in memory:
        if m["tid"] is not None:
            transfers[m["tid"]].append(
                (m["api_start"], m["api_end"], m["table"], m["id"])
            )
    for entries in transfers.values():
        entries.sort()
    for k in kernels:
        if k["api_id"] is not None:
            by_tid[k["tid"]].append((k["api_start"], k["api_end"], k["id"]))
    sql = """
    SELECT e.rowid AS id, e.start, e.end, e.globalTid, e.domainId,
           e.eventType, coalesce(s.value,e.text) AS label
    FROM NVTX_EVENTS AS e LEFT JOIN StringIds AS s ON s.id=e.textId
    WHERE e.eventType IN (59,60,70,71,75) AND e.endGlobalTid IS NULL
    ORDER BY e.start, e.rowid
    """
    domains = {}
    spans = []
    for row in db.execute(sql):
        tid = row["globalTid"]
        if tid is None:
            continue
        key = (tid & PID_MASK, row["domainId"])
        if row["eventType"] == 75:
            domains[key] = row["label"]
            continue
        calls = by_tid.get(tid)
        if not calls or row["end"] is None or not row["label"]:
            continue
        lo = bisect_left(calls, (row["start"],))
        hi = bisect_left(calls, (row["end"] + 1,))
        ids = [i for _, end, i in calls[lo:hi] if end <= row["end"]]
        if ids:
            name, axes = range_label(row["label"])
            if domains.get(key):
                name = domains[key] + ":" + name
            ops = transfers[tid]
            first = bisect_left(ops, (row["start"],))
            last = bisect_left(ops, (row["end"] + 1,))
            links = [
                [table, idx]
                for _, end, table, idx in ops[first:last]
                if end <= row["end"]
            ]
            spans.append(dict(row, name=name, point=axes, kernels=ids, memory=links))
    return spans


def _read(db, pid, device, lazy):
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA trusted_schema=OFF")
    version, missing = _schema(db, lazy)
    rows = _kernels(db, pid, device)
    gpu = db.execute(
        "SELECT id,name FROM TARGET_INFO_GPU WHERE id=?", (rows[0]["deviceId"],)
    ).fetchall()
    if len(gpu) != 1 or not gpu[0]["name"]:
        raise ValueError("Missing or ambiguous TARGET_INFO_GPU device")
    memory = []
    for table in (COPY, SET):
        if table not in missing:
            columns = ", ".join("m." + c for c in TABLES[table].split())
            memory.extend(
                dict(r, table=table)
                for r in db.execute(
                    f"""SELECT m.rowid AS id, {columns}, r.globalTid AS tid,
                               r.start AS api_start, r.end AS api_end
                        FROM {table} m LEFT JOIN {RUNTIME} r
                          ON m.correlationId=r.correlationId
                          AND m.globalPid=(r.globalTid & 0xFFFFFFFFFF000000)
                        WHERE m.globalPid=? AND m.deviceId=?""",
                    (rows[0]["globalPid"], rows[0]["deviceId"]),
                )
            )
    spans = [] if "NVTX_EVENTS" in missing else _ranges(db, rows, memory)
    return Trace(
        dict(gpu[0]),
        rows,
        spans,
        sorted(memory, key=lambda r: r["start"]),
        version,
        missing,
    )


def read_nsys(path: Path, *, pid=None, device=None, lazy=False, timeout=60) -> Trace:
    path = path.resolve(strict=True)
    if path.suffix == ".nsys-rep":
        with TemporaryDirectory(prefix="ade-nsys-") as tmp:
            export = Path(tmp) / "trace.sqlite"
            subprocess.run(
                [
                    NSYS,
                    "export",
                    "--type",
                    "sqlite",
                    "--lazy=false",
                    "--output",
                    str(export),
                    str(path),
                ],
                check=True,
                timeout=timeout,
                stdout=subprocess.DEVNULL,
            )
            return read_nsys(export, pid=pid, device=device)
    if path.suffix not in (".sqlite", ".sqlite3", ".db"):
        raise ValueError(f"Expected .nsys-rep or SQLite export, got {path.name}")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return _read(db, pid, device, lazy)
