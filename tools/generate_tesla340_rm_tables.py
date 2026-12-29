#!/usr/bin/env python3
"""Generate the offline 340.108 RM exported-control metadata tables.

Input is the committed machine-readable catalogue
``analysis/closed-driver-340/evidence/Tesla340RmControlCatalogue.json``,
decoded by ``analysis/closed-driver-340/tools/decode_rmapi_tables.py`` from the
proprietary 340.108 ``nv-kernel.o``.  No proprietary binary is needed to
regenerate, so ``--check`` is reproducible in CI.

The 340 catalogue groups 49 exported method tables by their external class ID
(the upper 16 bits of the full 32-bit method ID) and records the older 16-byte
method records ``{id u32, flags_size u32, handler u64}``.  The low 16 bits of
``flags_size`` are the parameter size and the high 16 bits are flags.

Usage:
    generate_tesla340_rm_tables.py [CATALOGUE_JSON] [--out FILE] [--check]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_INPUT = ROOT / "analysis/closed-driver-340/evidence/Tesla340RmControlCatalogue.json"
DEFAULT_OUTPUT = ROOT / "src/nvidia/src/rmapi/tesla340_tables.rs"

EXPECTED_SOURCE_SHA256 = "3f96873b00a2252fbb6610eb3ecc315ccc5b685a2fc7dd61a24a43ccac34b12e"
EXPECTED_SOURCE_SIZE = 14_248_040
EXPECTED_COUNTS = {
    "classes": 47,
    "method_tables": 49,
    "exported_methods": 997,
    "distinct_method_ids": 992,
}
HANDLER_RE = re.compile(r"^_nv(\d+)rm$")


class GenerationError(RuntimeError):
    """The catalogue does not have the shape this generator expects."""


def require_int(value: object, what: str, limit: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise GenerationError(f"{what} is not an integer: {value!r}")
    if not 0 <= value <= limit:
        raise GenerationError(f"{what} is outside 0..={limit}: {value!r}")
    return value


def load(path: pathlib.Path) -> tuple[dict, str]:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise GenerationError(f"{path}: invalid JSON: {exc}") from exc
    if data.get("source", {}).get("sha256") != EXPECTED_SOURCE_SHA256:
        raise GenerationError("source SHA-256 does not match the 340.108 nv-kernel.o")
    if data["source"].get("size") != EXPECTED_SOURCE_SIZE:
        raise GenerationError("source size does not match the 340.108 nv-kernel.o")
    if data.get("counts") != {
        "classes": EXPECTED_COUNTS["classes"],
        "method_tables": EXPECTED_COUNTS["method_tables"],
        "exported_methods": EXPECTED_COUNTS["exported_methods"],
        "distinct_method_ids": EXPECTED_COUNTS["distinct_method_ids"],
        "method_record_size": 16,
    }:
        raise GenerationError(f"unexpected catalogue counts: {data.get('counts')!r}")
    return data, digest


def build(data: dict) -> tuple[list[dict], list[dict], list[dict]]:
    classes = data["classes"]
    if len(classes) != EXPECTED_COUNTS["classes"]:
        raise GenerationError(f"{len(classes)} classes, expected {EXPECTED_COUNTS['classes']}")
    tables: list[dict] = []
    methods: list[dict] = []
    class_rows: list[dict] = []
    seen_ids: set[int] = set()
    for cls in sorted(classes, key=lambda item: item["class_id"]):
        class_id = require_int(cls["class_id"], "class_id", 0xFFFF)
        if class_id == 0:
            raise GenerationError("class_id 0 is not an exported class")
        class_tables = sorted(cls["tables"], key=lambda item: item["table_offset"])
        first_table = len(tables)
        for table in class_tables:
            offset = require_int(table["table_offset"], "table_offset", 0xFFFF_FFFF)
            first_method = len(methods)
            for method in sorted(table["methods"], key=lambda item: item["id"]):
                method_id = require_int(method["id"], "method id", 0xFFFF_FFFF)
                if method_id >> 16 != class_id:
                    raise GenerationError(
                        f"method 0x{method_id:08x} does not belong to class 0x{class_id:04x}")
                flags_size = require_int(method["flags_size"], "flags_size", 0xFFFF_FFFF)
                flags = require_int(method["flags"], "flags", 0xFFFF)
                parameter_size = require_int(method["parameter_size"], "parameter_size", 0xFFFF)
                if flags_size != ((flags << 16) | parameter_size):
                    raise GenerationError(f"method 0x{method_id:08x} flags/size split mismatch")
                handler = require_int(method["handler"], "handler", 0xFFFF_FFFF)
                handler_address = require_int(method["handler_address"], "handler_address", 0xFFFF_FFFF)
                symbol = method.get("handler_symbol", "")
                if symbol:
                    match = HANDLER_RE.match(symbol)
                    if match is None or int(match.group(1)) != handler:
                        raise GenerationError(
                            f"method 0x{method_id:08x} handler symbol {symbol!r} disagrees with {handler}")
                seen_ids.add(method_id)
                methods.append({
                    "class_id": class_id,
                    "id": method_id,
                    "flags_size": flags_size,
                    "flags": flags,
                    "parameter_size": parameter_size,
                    "handler": handler,
                    "handler_address": handler_address,
                })
            tables.append({
                "class_id": class_id,
                "table_offset": offset,
                "first_method": first_method,
                "method_count": len(methods) - first_method,
            })
        class_rows.append({
            "class_id": class_id,
            "first_table": first_table,
            "table_count": len(tables) - first_table,
        })
    if len(tables) != EXPECTED_COUNTS["method_tables"]:
        raise GenerationError(f"{len(tables)} tables, expected {EXPECTED_COUNTS['method_tables']}")
    if len(methods) != EXPECTED_COUNTS["exported_methods"]:
        raise GenerationError(f"{len(methods)} methods, expected {EXPECTED_COUNTS['exported_methods']}")
    if len(seen_ids) != EXPECTED_COUNTS["distinct_method_ids"]:
        raise GenerationError(f"{len(seen_ids)} distinct ids, expected {EXPECTED_COUNTS['distinct_method_ids']}")
    if sum(row["table_count"] for row in class_rows) != len(tables):
        raise GenerationError("class table ranges do not cover every table")
    return class_rows, tables, methods


def render(class_rows: list[dict], tables: list[dict], methods: list[dict], digest: str) -> str:
    lines = [
        "// Generated by tools/generate_tesla340_rm_tables.py; do not edit",
        "//! Offline metadata of the NVIDIA 340.108 RM exported-control catalogue:",
        "//! 47 classes, 49 method tables and 997 exported control methods (992 distinct ids).",
        "//!",
        f"//! Decoded from 340.108 `nv-kernel.o` SHA-256 `{EXPECTED_SOURCE_SHA256}`",
        f"//! ({EXPECTED_SOURCE_SIZE} bytes); catalogue JSON SHA-256 `{digest}`.",
        "//! Each table is a contiguous 16-byte-aligned `.rodata` run of",
        "//! `{id u32, flags_size u32, handler u64}` records ending at handler 0 with",
        "//! flags_size 0x0000ffff. Parameter size is the low 16 bits of flags_size; flags",
        "//! are the high 16 bits. The upper 16 bits of a nonzero method id name its class.",
        "",
        "/// SHA-256 of the input `Tesla340RmControlCatalogue.json`.",
        "pub const INPUT_JSON_SHA256: &str =",
        f'    "{digest}";',
        "",
        "/// SHA-256 of the 340.108 `nv-kernel.o` the catalogue was decoded from.",
        "pub const SOURCE_KO_SHA256: &str =",
        f'    "{EXPECTED_SOURCE_SHA256}";',
        "",
        "/// Size in bytes of that `nv-kernel.o`.",
        f"pub const SOURCE_KO_SIZE: u32 = {EXPECTED_SOURCE_SIZE};",
        "",
        "/// One exported 340 RM-control method record.",
        "#[derive(Clone, Copy, Debug, PartialEq, Eq)]",
        "pub struct Tesla340ControlMethod {",
        "    /// External class ID encoded in the upper 16 bits of `id`.",
        "    pub class_id: u16,",
        "    /// Full 32-bit method ID.",
        "    pub id: u32,",
        "    /// Raw packed `flags_size` word (`flags << 16 | parameter_size`).",
        "    pub flags_size: u32,",
        "    /// Raw high-16-bit flags word (bit semantics not yet ported).",
        "    pub flags: u16,",
        "    /// Exported parameter-block size in bytes (0: no fixed size check).",
        "    pub parameter_size: u16,",
        "    /// Numeric part of `_nv<handler>rm`; 0 when the handler has no symbol name.",
        "    pub handler: u32,",
        "    /// Handler `.text` offset in 340.108 `nv-kernel.o`.",
        "    pub handler_address: u32,",
        "}",
        "",
        "const fn m(",
        "    class_id: u16,",
        "    id: u32,",
        "    flags_size: u32,",
        "    flags: u16,",
        "    parameter_size: u16,",
        "    handler: u32,",
        "    handler_address: u32,",
        ") -> Tesla340ControlMethod {",
        "    Tesla340ControlMethod {",
        "        class_id,",
        "        id,",
        "        flags_size,",
        "        flags,",
        "        parameter_size,",
        "        handler,",
        "        handler_address,",
        "    }",
        "}",
        "",
        "/// One 340 `.rodata` exported-method table and its slice of [`METHODS`].",
        "#[derive(Clone, Copy, Debug, PartialEq, Eq)]",
        "pub struct Tesla340MethodTable {",
        "    pub class_id: u16,",
        "    /// `.rodata` offset of the table's first 16-byte record.",
        "    pub table_offset: u32,",
        "    /// Index of the first method in [`METHODS`].",
        "    pub first_method: u16,",
        "    /// Number of methods in [`METHODS`] owned by this table.",
        "    pub method_count: u16,",
        "}",
        "",
        "const fn t(",
        "    class_id: u16,",
        "    table_offset: u32,",
        "    first_method: u16,",
        "    method_count: u16,",
        ") -> Tesla340MethodTable {",
        "    Tesla340MethodTable {",
        "        class_id,",
        "        table_offset,",
        "        first_method,",
        "        method_count,",
        "    }",
        "}",
        "",
        "/// One external class's range in [`TABLES`].",
        "#[derive(Clone, Copy, Debug, PartialEq, Eq)]",
        "pub struct Tesla340Class {",
        "    pub class_id: u16,",
        "    pub first_table: u16,",
        "    pub table_count: u16,",
        "}",
        "",
        "const fn c(class_id: u16, first_table: u16, table_count: u16) -> Tesla340Class {",
        "    Tesla340Class {",
        "        class_id,",
        "        first_table,",
        "        table_count,",
        "    }",
        "}",
        "",
        "/// External classes with exported methods, sorted by class ID.",
        "#[rustfmt::skip]",
        f"pub static CLASSES: [Tesla340Class; {len(class_rows)}] = [",
    ]
    for row in class_rows:
        lines.append(
            f"    c({row['class_id']:#06x}, {row['first_table']}, {row['table_count']}),"
        )
    lines += [
        "];",
        "",
        "/// Exported method tables grouped by class ID, then `.rodata` offset.",
        "#[rustfmt::skip]",
        f"pub static TABLES: [Tesla340MethodTable; {len(tables)}] = [",
    ]
    for row in tables:
        lines.append(
            f"    t({row['class_id']:#06x}, {row['table_offset']:#x}, "
            f"{row['first_method']}, {row['method_count']}),"
        )
    lines += [
        "];",
        "",
        "/// Exported methods grouped by table, sorted by method ID inside each table.",
        "#[rustfmt::skip]",
        f"pub static METHODS: [Tesla340ControlMethod; {len(methods)}] = [",
    ]
    for method in methods:
        lines.append(
            f"    m({method['class_id']:#06x}, {method['id']:#010x}, "
            f"{method['flags_size']:#x}, {method['flags']:#x}, "
            f"{method['parameter_size']}, {method['handler']}, "
            f"{method['handler_address']:#x}),"
        )
    lines.append("];")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("catalogue", nargs="?", default=str(DEFAULT_INPUT))
    ap.add_argument("--out", default=str(DEFAULT_OUTPUT))
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    data, digest = load(pathlib.Path(args.catalogue))
    class_rows, tables, methods = build(data)
    text = render(class_rows, tables, methods, digest)
    out = pathlib.Path(args.out)
    if args.check:
        if not out.exists() or out.read_text() != text:
            print(f"{out} is stale; run tools/generate_tesla340_rm_tables.py", file=sys.stderr)
            return 1
        print(f"{out} is current")
        return 0
    out.write_text(text)
    print(f"wrote {out}: {len(class_rows)} classes, {len(tables)} tables, {len(methods)} methods")
    return 0


if __name__ == "__main__":
    sys.exit(main())
