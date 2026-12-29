#!/usr/bin/env python3
"""Decode NVIDIA 340.108 RM exported-control method tables.

The 340 `nv-kernel.o` uses an older 16-byte exported-method record
`{method_id u32, flags_size u32, handler u64}` (relocated pointer) instead of
the 470/580 NVOC 32/40-byte records.  The low 16 bits of `flags_size` are the
parameter size and the high 16 bits are the method flags.  Each class table is
a contiguous 16-byte-aligned run in `.rodata` ending at a terminator record
with handler 0 and flags 0xffff; zero-id placeholder entries with a non-zero
handler are part of the table.

A table belongs to the class encoded in the upper 16 bits of its non-zero
method IDs.  The 340 object references each exported table from a tiny
constructor wrapper in `.text` (`mov $table, %rsi; jmp _nv015090rm`), whose
method-selection helper is `_nv015092rm` / the lookup at 0x519d60.

Usage:
    decode_rmapi_tables.py <nv-kernel.o> --out-json catalogue.json \
        --out-text catalogue.txt
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import pathlib
import re
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))
from decode_rmapi_tables import Obj  # noqa: E402  (pyelftools-backed ELF reader)

METHOD_RECORD_SIZE = 16
TERMINATOR_FLAGS_SIZE = 0x0000FFFF
HANDLER_RE = re.compile(r"^_nv(\d+)rm$")
EXPECTED_SHA256 = "3f96873b00a2252fbb6610eb3ecc315ccc5b685a2fc7dd61a24a43ccac34b12e"


def parse_handler(symbol: str) -> int:
    match = HANDLER_RE.match(symbol)
    return int(match.group(1)) if match else 0


def record(o: Obj, offset: int):
    """One 16-byte method record if its +8 handler relocation points to .text."""
    rodata = ".rodata"
    data = o.bytes(rodata)
    if offset < 0 or offset + METHOD_RECORD_SIZE > len(data):
        return None
    relocation = o.rel.get(rodata, {}).get(offset + 8)
    if not relocation or relocation[0] != ".text":
        return None
    method_id, flags_size = struct.unpack_from("<II", data, offset)
    if method_id == 0xFFFFFFFF or flags_size >= 0x10000000:
        return None
    return method_id, flags_size, relocation


def decode(path: pathlib.Path) -> dict:
    o = Obj(str(path))
    if o.sha256 != EXPECTED_SHA256:
        raise SystemExit(f"unexpected 340.108 nv-kernel.o SHA-256: {o.sha256}")
    data = o.bytes(".rodata")

    # Every .text reference to a .rodata method-table start is an immediate
    # section relocation.  Find the maximal 16-byte runs they point at.
    text_rodata_refs = set()
    for site_section, relocations in o.rel.items():
        if site_section != ".text":
            continue
        for _site, (target_section, target_offset, _symbol) in relocations.items():
            if target_section == ".rodata":
                text_rodata_refs.add(target_offset)

    blocks = []
    offset = 0
    while offset + METHOD_RECORD_SIZE <= len(data):
        if record(o, offset) is None:
            offset += METHOD_RECORD_SIZE
            continue
        start = offset
        records = []
        while record(o, offset) is not None:
            records.append((offset, record(o, offset)))
            offset += METHOD_RECORD_SIZE
        nonzero = [(site, row) for site, row in records if row[0] != 0]
        if not nonzero:
            continue
        prefixes = collections.Counter(row[0] >> 16 for _site, row in nonzero)
        blocks.append((start, records, prefixes))

    tables = []
    skipped_refs = []
    for start, records, prefixes in sorted(blocks, key=lambda item: item[0]):
        if start not in text_rodata_refs:
            continue
        if len(prefixes) != 1 or next(iter(prefixes)) == 0:
            # Internal callback/RC tables encode small method indices (high
            # 16 bits zero), not 0x<Class><cmd> RM control method IDs.
            if next(iter(prefixes)) != 0 and len(prefixes) == 1:
                skipped_refs.append(start)
            continue
        class_id = next(iter(prefixes))
        methods = []
        for site, (method_id, flags_size, relocation) in records:
            if method_id == 0:
                continue
            target_section, handler_address, relocation_symbol = relocation
            assert target_section == ".text"
            symbol = o.at.get((".text", handler_address)) or relocation_symbol or ""
            methods.append({
                "id": method_id,
                "flags_size": flags_size,
                "flags": flags_size >> 16,
                "parameter_size": flags_size & 0xFFFF,
                "handler": parse_handler(symbol),
                "handler_symbol": symbol,
                "handler_address": handler_address,
                "record_offset": site,
            })
        methods.sort(key=lambda item: item["id"])
        tables.append({
            "class_id": class_id,
            "table_offset": start,
            "record_count": len(records),
            "methods": methods,
        })

    if skipped_refs:
        raise SystemExit(f"referenced method-like blocks with unexpected class prefixes: {skipped_refs}")
    if not tables:
        raise SystemExit("no 340 RM method tables found")

    by_class = collections.defaultdict(list)
    for table in tables:
        by_class[table["class_id"]].append(table)
    classes = []
    for class_id in sorted(by_class):
        class_tables = sorted(by_class[class_id], key=lambda item: item["table_offset"])
        classes.append({
            "class_id": class_id,
            "tables": class_tables,
            "methods": sum(len(table["methods"]) for table in class_tables),
        })

    methods = [method for table in tables for method in table["methods"]]
    distinct_ids = {method["id"] for method in methods}
    counts = {
        "classes": len(classes),
        "method_tables": len(tables),
        "exported_methods": len(methods),
        "distinct_method_ids": len(distinct_ids),
        "method_record_size": METHOD_RECORD_SIZE,
    }
    if len(methods) != len(distinct_ids) and len(distinct_ids) != 992:
        raise SystemExit(f"unexpected duplicate method-id count: {len(methods)} / {len(distinct_ids)}")
    return {
        "source": {
            "path": str(path),
            "sha256": o.sha256,
            "size": len(o.raw),
        },
        "layout": {
            "method_record_size": METHOD_RECORD_SIZE,
            "method_record": "method_id u32 +0, flags_size u32 +4, handler pointer +8",
            "flags_size": "parameter_size = low 16 bits, flags = high 16 bits",
            "terminator": "handler pointer +8 is zero; flags_size 0x0000ffff",
            "table_alignment": 16,
        },
        "counts": counts,
        "classes": classes,
    }


def render_text(catalogue: dict) -> str:
    source = catalogue["source"]
    counts = catalogue["counts"]
    lines = [
        "NVIDIA 340.108 RM exported-control catalogue (GT216 / Tesla 2.0 oracle)",
        "",
        f"source: nv-kernel.o SHA-256 {source['sha256']}, {source['size']} bytes",
        f"classes: {counts['classes']}, method tables: {counts['method_tables']}, "
        f"exported methods: {counts['exported_methods']}, distinct ids: {counts['distinct_method_ids']}",
        "method record: id u32 +0, flags_size u32 +4 (size low16, flags high16), handler ptr +8",
        "",
        "class_id | table_offset | methods | first_id | last_id | flags-set",
        "---|---|---|---|---|---",
    ]
    for cls in catalogue["classes"]:
        for table in cls["tables"]:
            methods = table["methods"]
            flags = sorted({m["flags"] for m in methods})
            lines.append(
                f"0x{cls['class_id']:04x} | .rodata+0x{table['table_offset']:x} | "
                f"{len(methods)} | 0x{methods[0]['id']:08x} | "
                f"0x{methods[-1]['id']:08x} | {flags}"
            )
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("object")
    ap.add_argument("--out-json")
    ap.add_argument("--out-text")
    args = ap.parse_args()
    catalogue = decode(pathlib.Path(args.object))
    raw = (json.dumps(catalogue, indent=1) + "\n").encode()
    if args.out_json:
        pathlib.Path(args.out_json).write_bytes(raw)
    if args.out_text:
        pathlib.Path(args.out_text).write_text(render_text(catalogue))
    counts = catalogue["counts"]
    print(
        f"{catalogue['source']['sha256']}: {counts['classes']} classes, "
        f"{counts['method_tables']} tables, {counts['exported_methods']} methods, "
        f"{counts['distinct_method_ids']} distinct ids"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
