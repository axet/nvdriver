#!/usr/bin/env python3
"""Generate the offline 340.108 RM class-descriptor metadata table.

Input is the committed fixture
``analysis/closed-driver-340/evidence/Tesla340ClassMetadata.json`` extracted
from the 133-row `.rodata` class table at ``.rodata + 0x17c3c0`` of
340.108 ``nv-kernel.o``.  The table has 110 live classes and 23 empty rows;
three fallback descriptors follow it.

Usage:
    generate_tesla340_classes.py [FIXTURE_JSON] [--out FILE] [--check]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_INPUT = ROOT / "analysis/closed-driver-340/evidence/Tesla340ClassMetadata.json"
DEFAULT_OUTPUT = ROOT / "src/nvidia/src/rmapi/tesla340_classes.rs"

EXPECTED_SOURCE_SHA256 = "3f96873b00a2252fbb6610eb3ecc315ccc5b685a2fc7dd61a24a43ccac34b12e"
EXPECTED_SOURCE_SIZE = 14_248_040
EXPECTED_TABLE = {
    "section": ".rodata",
    "section_offset": 0x17C3C0,
    "count_word_offset": 0x17E500,
    "count": 133,
    "stride": 64,
    "live_rows": 110,
    "empty_rows": 23,
}
EXPECTED_LAYOUT = {
    "class_id": 0x00,
    "alloc_handler": 0x08,
    "pre_handler": 0x10,
    "post_handler": 0x18,
    "flags": 0x20,
    "internal_class_id": 0x28,
    "free_handler": 0x30,
    "teardown_flags": 0x38,
}
EXPECTED_FALLBACKS = {
    "class4-parent-type9": 0x17E520,
    "class4-parent-type10": 0x17E560,
    "missing-class-default": 0x17E5A0,
}


class GenerationError(RuntimeError):
    pass


def require_int(value: object, what: str, limit: int = 0xFFFF_FFFF) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise GenerationError(f"{what} is not an integer: {value!r}")
    if not 0 <= value <= limit:
        raise GenerationError(f"{what} is outside 0..={limit}: {value!r}")
    return value


def load_handlers(row: dict, what: str) -> dict:
    handlers = {}
    for field in ("alloc_handler", "pre_handler", "post_handler", "free_handler"):
        value = row.get(field)
        if value is None:
            raise GenerationError(f"{what}: missing {field}")
        handlers[field] = require_int(value, f"{what} {field}")
    return handlers


def load(path: pathlib.Path) -> tuple[dict, str]:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise GenerationError(f"{path}: invalid JSON: {exc}") from exc
    source = data.get("source", {})
    if source.get("sha256") != EXPECTED_SOURCE_SHA256 or source.get("size") != EXPECTED_SOURCE_SIZE:
        raise GenerationError("source identity does not match the 340.108 nv-kernel.o")
    if data.get("table") != EXPECTED_TABLE:
        raise GenerationError(f"unexpected class table metadata: {data.get('table')!r}")
    if data.get("layout") != EXPECTED_LAYOUT:
        raise GenerationError(f"unexpected class row layout: {data.get('layout')!r}")

    classes = data.get("classes", [])
    if len(classes) != EXPECTED_TABLE["live_rows"]:
        raise GenerationError(
            f"{len(classes)} live classes, expected {EXPECTED_TABLE['live_rows']}")
    rows = []
    seen = set()
    for item in classes:
        cls = require_int(item.get("class_id"), "class id", 0xFFFF)
        if cls in seen:
            raise GenerationError(f"duplicate class id {cls:#x}")
        seen.add(cls)
        index = require_int(item.get("table_index"), f"class {cls:#x} table_index", 0xFF)
        row_offset = require_int(item.get("row_offset"), f"class {cls:#x} row_offset")
        if row_offset != EXPECTED_TABLE["section_offset"] + index * EXPECTED_TABLE["stride"]:
            raise GenerationError(f"class {cls:#x}: inconsistent row offset {row_offset:#x}")
        internal = require_int(item.get("internal_class_id"), f"class {cls:#x} internal id")
        if internal != cls:
            raise GenerationError(
                f"class {cls:#x}: internal class id {internal:#x} differs from external id")
        handlers = load_handlers(item, f"class {cls:#x}")
        rows.append({
            "class_id": cls,
            "internal_class_id": internal,
            "alloc_handler": handlers["alloc_handler"],
            "pre_handler": handlers["pre_handler"],
            "post_handler": handlers["post_handler"],
            "free_handler": handlers["free_handler"],
            "flags": require_int(item.get("flags"), f"class {cls:#x} flags"),
            "teardown_flags": require_int(
                item.get("teardown_flags"), f"class {cls:#x} teardown_flags"),
        })
    rows.sort(key=lambda row: row["class_id"])
    if len({row["class_id"] for row in rows}) != len(rows):
        raise GenerationError("live classes are not unique")

    empty = data.get("empty_rows", [])
    if len(empty) != EXPECTED_TABLE["empty_rows"]:
        raise GenerationError(
            f"{len(empty)} empty rows, expected {EXPECTED_TABLE['empty_rows']}")
    for item in empty:
        index = require_int(item.get("table_index"), "empty row table_index", 0xFF)
        row_offset = require_int(item.get("row_offset"), "empty row row_offset")
        if row_offset != EXPECTED_TABLE["section_offset"] + index * EXPECTED_TABLE["stride"]:
            raise GenerationError(f"empty row {index}: inconsistent row offset {row_offset:#x}")
        if item.get("class_id") != 0xFFFFFFFF or item.get("internal_class_id") != 0xFFFFFFFF:
            raise GenerationError(f"empty row {index}: class IDs are not 0xffffffff")

    fallbacks = data.get("fallbacks", [])
    if len(fallbacks) != len(EXPECTED_FALLBACKS):
        raise GenerationError(f"{len(fallbacks)} fallbacks, expected {len(EXPECTED_FALLBACKS)}")
    fallback_rows = []
    seen_roles = set()
    for item in fallbacks:
        role = item.get("role")
        if role not in EXPECTED_FALLBACKS or role in seen_roles:
            raise GenerationError(f"unexpected fallback role: {role!r}")
        seen_roles.add(role)
        offset = require_int(item.get("section_offset"), f"fallback {role} offset")
        if offset != EXPECTED_FALLBACKS[role]:
            raise GenerationError(f"fallback {role}: offset {offset:#x} is not {EXPECTED_FALLBACKS[role]:#x}")
        cls = require_int(item.get("class_id"), f"fallback {role} class id", 0xFFFF)
        internal = require_int(item.get("internal_class_id"), f"fallback {role} internal id")
        if internal != cls:
            raise GenerationError(f"fallback {role}: internal id differs from class id")
        handlers = load_handlers(item, f"fallback {role}")
        fallback_rows.append({
            "role": role,
            "section_offset": offset,
            "class_id": cls,
            "internal_class_id": internal,
            "alloc_handler": handlers["alloc_handler"],
            "pre_handler": handlers["pre_handler"],
            "post_handler": handlers["post_handler"],
            "free_handler": handlers["free_handler"],
            "flags": require_int(item.get("flags"), f"fallback {role} flags"),
            "teardown_flags": require_int(
                item.get("teardown_flags"), f"fallback {role} teardown_flags"),
        })
    fallback_rows.sort(key=lambda row: row["section_offset"])
    return {"classes": rows, "fallbacks": fallback_rows}, digest


def render(rows: list[dict], fallbacks: list[dict], digest: str) -> str:
    lines = [
        "// Generated by tools/generate_tesla340_classes.py; do not edit",
        "//! Offline metadata of the NVIDIA 340.108 RM class descriptors:",
        "//! 133 `.rodata` rows (110 live classes, 23 empty rows) and 3 fallbacks.",
        "//!",
        f"//! Decoded from 340.108 `nv-kernel.o` SHA-256 `{EXPECTED_SOURCE_SHA256}`",
        f"//! ({EXPECTED_SOURCE_SIZE} bytes); fixture JSON SHA-256 `{digest}`.",
        "//!",
        "//! A row is 64 bytes in `.rodata+0x17c3c0` (count `0x85` at",
        "//! `.rodata+0x17e500`).  `FUN_005fdde0` selects it by class ID;",
        "//! `FUN_005ff910` calls pre (+0x10), alloc (+0x08), post (+0x18), and",
        "//! `FUN_006044d0` calls free (+0x30).  On all 110 live rows the internal",
        "//! class ID (+0x28) equals the external class ID (+0x00).",
        "",
        "/// SHA-256 of the input `Tesla340ClassMetadata.json`.",
        "pub const CLASS_JSON_SHA256: &str =",
        f'    "{digest}";',
        "",
        "/// `.rodata` offset of the first class descriptor row.",
        f"pub const TABLE_RODATA_OFFSET: u32 = {EXPECTED_TABLE['section_offset']:#x};",
        "/// `.rodata` offset of the table's `0x85` row-count word.",
        f"pub const TABLE_COUNT_OFFSET: u32 = {EXPECTED_TABLE['count_word_offset']:#x};",
        "/// Table row count including empty `0xffffffff` rows.",
        f"pub const TABLE_ROWS: u16 = {EXPECTED_TABLE['count']};",
        "/// Live class rows in the table.",
        f"pub const LIVE_CLASSES: u16 = {EXPECTED_TABLE['live_rows']};",
        "/// Empty `0xffffffff` rows in the table.",
        f"pub const EMPTY_ROW_COUNT: u16 = {EXPECTED_TABLE['empty_rows']};",
        "",
        "/// One live 340 RM class descriptor row.",
        "#[derive(Clone, Copy, Debug, PartialEq, Eq)]",
        "pub struct Tesla340ClassInfo {",
        "    /// External class ID (row +0x00).",
        "    pub class_id: u16,",
        "    /// Internal class ID (row +0x28; equals class_id on every live row).",
        "    pub internal_class_id: u32,",
        "    /// `.text` offset of the allocation/constructor handler (row +0x08).",
        "    pub alloc_handler: u32,",
        "    /// `.text` offset of the pre-allocation handler (row +0x10).",
        "    pub pre_handler: u32,",
        "    /// `.text` offset of the post-allocation handler (row +0x18).",
        "    pub post_handler: u32,",
        "    /// `.text` offset of the free/destructor handler (row +0x30).",
        "    pub free_handler: u32,",
        "    /// Raw class flag word (row +0x20; bit 0 is tested by the common pre-handler).",
        "    pub flags: u32,",
        "    /// Raw teardown flag word (row +0x38; bits 0/1 are tested by the free path).",
        "    pub teardown_flags: u32,",
        "}",
        "",
        "const fn c(",
        "    class_id: u16,",
        "    internal_class_id: u32,",
        "    alloc_handler: u32,",
        "    pre_handler: u32,",
        "    post_handler: u32,",
        "    free_handler: u32,",
        "    flags: u32,",
        "    teardown_flags: u32,",
        ") -> Tesla340ClassInfo {",
        "    Tesla340ClassInfo {",
        "        class_id,",
        "        internal_class_id,",
        "        alloc_handler,",
        "        pre_handler,",
        "        post_handler,",
        "        free_handler,",
        "        flags,",
        "        teardown_flags,",
        "    }",
        "}",
        "",
        "/// Live class descriptors, sorted by class ID.",
        "#[rustfmt::skip]",
        f"pub static CLASS_INFO: [Tesla340ClassInfo; {len(rows)}] = [",
    ]
    for row in rows:
        lines.append(
            f"    c({row['class_id']:#06x}, {row['internal_class_id']:#x}, "
            f"{row['alloc_handler']:#x}, {row['pre_handler']:#x}, "
            f"{row['post_handler']:#x}, {row['free_handler']:#x}, "
            f"{row['flags']:#x}, {row['teardown_flags']:#x}),"
        )
    lines += [
        "];",
        "",
        "/// One fallback class descriptor following the main table.",
        "#[derive(Clone, Copy, Debug, PartialEq, Eq)]",
        "pub struct Tesla340FallbackClassInfo {",
        "    /// Role recovered from `FUN_005fdde0`'s miss path.",
        "    pub role: &'static str,",
        "    /// `.rodata` offset of this synthetic descriptor row.",
        "    pub section_offset: u32,",
        "    pub class_id: u16,",
        "    pub internal_class_id: u32,",
        "    pub alloc_handler: u32,",
        "    pub pre_handler: u32,",
        "    pub post_handler: u32,",
        "    pub free_handler: u32,",
        "    pub flags: u32,",
        "    pub teardown_flags: u32,",
        "}",
        "",
        "const fn f(",
        "    role: &'static str,",
        "    section_offset: u32,",
        "    class_id: u16,",
        "    internal_class_id: u32,",
        "    alloc_handler: u32,",
        "    pre_handler: u32,",
        "    post_handler: u32,",
        "    free_handler: u32,",
        "    flags: u32,",
        "    teardown_flags: u32,",
        ") -> Tesla340FallbackClassInfo {",
        "    Tesla340FallbackClassInfo {",
        "        role,",
        "        section_offset,",
        "        class_id,",
        "        internal_class_id,",
        "        alloc_handler,",
        "        pre_handler,",
        "        post_handler,",
        "        free_handler,",
        "        flags,",
        "        teardown_flags,",
        "    }",
        "}",
        "",
        "/// Fallback descriptors in `.rodata` order.",
        "#[rustfmt::skip]",
        f"pub static FALLBACKS: [Tesla340FallbackClassInfo; {len(fallbacks)}] = [",
    ]
    for row in fallbacks:
        lines.append(
            f'    f("{row["role"]}", {row["section_offset"]:#x}, '
            f'{row["class_id"]:#06x}, {row["internal_class_id"]:#x}, '
            f'{row["alloc_handler"]:#x}, {row["pre_handler"]:#x}, '
            f'{row["post_handler"]:#x}, {row["free_handler"]:#x}, '
            f'{row["flags"]:#x}, {row["teardown_flags"]:#x}),'
        )
    lines.append("];")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("fixture", nargs="?", default=str(DEFAULT_INPUT))
    ap.add_argument("--out", default=str(DEFAULT_OUTPUT))
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    data, digest = load(pathlib.Path(args.fixture))
    text = render(data["classes"], data["fallbacks"], digest)
    out = pathlib.Path(args.out)
    if args.check:
        if not out.exists() or out.read_text() != text:
            print(f"{out} is stale; run tools/generate_tesla340_classes.py", file=sys.stderr)
            return 1
        print(f"{out} is current")
        return 0
    out.write_text(text)
    print(
        f"wrote {out}: {len(data['classes'])} live classes, "
        f"{len(data['fallbacks'])} fallback rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
