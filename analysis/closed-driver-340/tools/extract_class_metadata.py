#!/usr/bin/env python3
"""Extract the 340.108 RM class descriptor table by decoding `.rodata` rows.

The 340 RM allocates objects through the 133-row `.rodata` table at
`.rodata + 0x17c3c0` (stride 64).  `FUN_005fdde0` scans it by class ID; the
count word at `.rodata + 0x17e500` is 0x85 (133), followed by three fallback
descriptors for the class-4/type-9, class-4/type-10 and default-miss cases.

Each row is:
  +0x00 class_id u32            +0x28 internal_class_id u32
  +0x08 alloc/ctor .text ptr    +0x30 free .text ptr
  +0x10 pre-alloc .text ptr     +0x38 teardown flag word
  +0x18 post-alloc .text ptr
  +0x20 class flag word

All pointer fields are ELF relocations into `.text`.  The fixture records
live rows in class-ID order, the 23 empty rows, and the three fallbacks.

Usage:
    extract_class_metadata.py <nv-kernel.o> --out Tesla340ClassMetadata.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))
from decode_rmapi_tables import Obj  # noqa: E402

EXPECTED_SHA256 = "3f96873b00a2252fbb6610eb3ecc315ccc5b685a2fc7dd61a24a43ccac34b12e"
EXPECTED_SIZE = 14_248_040
TABLE_OFFSET = 0x17C3C0
ROW_STRIDE = 0x40
ROW_WORDS = 16
ROW_COUNT = 0x85
COUNT_WORD_OFFSET = TABLE_OFFSET + ROW_COUNT * ROW_STRIDE
EXPECTED_LIVE = 110
EXPECTED_EMPTY = 133 - EXPECTED_LIVE
POINTER_FIELDS = {
    "alloc_handler": 0x08,
    "pre_handler": 0x10,
    "post_handler": 0x18,
    "free_handler": 0x30,
}
FALLBACKS = [
    (0x17E520, "class4-parent-type9"),
    (0x17E560, "class4-parent-type10"),
    (0x17E5A0, "missing-class-default"),
]


class ExtractError(RuntimeError):
    pass


def pointer(o: Obj, row_offset: int, field_offset: int, what: str) -> int | None:
    relocation = o.rel.get(".rodata", {}).get(row_offset + field_offset)
    if relocation is None:
        return None
    section, address, _symbol = relocation
    if section != ".text":
        raise ExtractError(
            f"{what} at .rodata+{row_offset + field_offset:#x} points to {section}, not .text")
    return address


def row(o: Obj, row_offset: int, what: str) -> dict:
    data = o.bytes(".rodata")
    if row_offset < 0 or row_offset + ROW_STRIDE > len(data):
        raise ExtractError(f"{what}: row at .rodata+{row_offset:#x} is out of bounds")
    words = struct.unpack_from(f"<{ROW_WORDS}I", data, row_offset)
    for index in (1, 3, 5, 7, 9, 11, 13, 15):
        if words[index] != 0:
            raise ExtractError(
                f"{what}: unexpected word at .rodata+{row_offset + index * 4:#x} = {words[index]:#x}")
    handlers = {}
    for name, field_offset in POINTER_FIELDS.items():
        handlers[name] = pointer(o, row_offset, field_offset, f"{what} {name}")
    return {
        "class_id": words[0],
        "internal_class_id": words[10],
        "alloc_handler": handlers["alloc_handler"],
        "pre_handler": handlers["pre_handler"],
        "post_handler": handlers["post_handler"],
        "flags": words[8],
        "free_handler": handlers["free_handler"],
        "teardown_flags": words[14],
    }


def decode(path: pathlib.Path) -> dict:
    o = Obj(str(path))
    if o.sha256 != EXPECTED_SHA256:
        raise SystemExit(f"unexpected 340.108 nv-kernel.o SHA-256: {o.sha256}")
    if len(o.raw) != EXPECTED_SIZE:
        raise SystemExit(f"unexpected 340.108 nv-kernel.o size: {len(o.raw)}")
    data = o.bytes(".rodata")
    count = struct.unpack_from("<I", data, COUNT_WORD_OFFSET)[0]
    if count != ROW_COUNT:
        raise ExtractError(
            f"class table count at .rodata+{COUNT_WORD_OFFSET:#x} is {count:#x}, expected {ROW_COUNT:#x}")

    live = []
    empty = []
    seen = set()
    for index in range(ROW_COUNT):
        row_offset = TABLE_OFFSET + index * ROW_STRIDE
        entry = row(o, row_offset, f"row {index}")
        entry["table_index"] = index
        entry["row_offset"] = row_offset
        if entry["class_id"] == 0xFFFFFFFF:
            if entry["internal_class_id"] != 0xFFFFFFFF:
                raise ExtractError(
                    f"row {index}: empty class does not carry 0xffffffff internal id")
            empty.append(entry)
            continue
        if entry["class_id"] > 0xFFFF:
            raise ExtractError(f"row {index}: class id {entry['class_id']:#x} is not 16-bit")
        if entry["internal_class_id"] != entry["class_id"]:
            raise ExtractError(
                f"row {index}: class {entry['class_id']:#x} internal id "
                f"{entry['internal_class_id']:#x} differs")
        if entry["class_id"] in seen:
            raise ExtractError(f"row {index}: duplicate class id {entry['class_id']:#x}")
        seen.add(entry["class_id"])
        for name in POINTER_FIELDS:
            if entry[name] is None:
                raise ExtractError(f"row {index}: class {entry['class_id']:#x} missing {name}")
        live.append(entry)

    if len(live) != EXPECTED_LIVE or len(empty) != EXPECTED_EMPTY:
        raise ExtractError(
            f"expected {EXPECTED_LIVE} live and {EXPECTED_EMPTY} empty rows, "
            f"got {len(live)} and {len(empty)}")

    fallbacks = []
    for offset, role in FALLBACKS:
        entry = row(o, offset, f"fallback {role}")
        if entry["internal_class_id"] != entry["class_id"]:
            raise ExtractError(f"fallback {role}: internal id differs from class id")
        for name in POINTER_FIELDS:
            if entry[name] is None:
                raise ExtractError(f"fallback {role}: missing {name}")
        fallbacks.append({
            "role": role,
            "section_offset": offset,
            "class_id": entry["class_id"],
            "internal_class_id": entry["internal_class_id"],
            "alloc_handler": entry["alloc_handler"],
            "pre_handler": entry["pre_handler"],
            "post_handler": entry["post_handler"],
            "free_handler": entry["free_handler"],
            "flags": entry["flags"],
            "teardown_flags": entry["teardown_flags"],
        })

    live.sort(key=lambda item: item["class_id"])
    fixture = {
        "source": {"path": str(path), "sha256": o.sha256, "size": len(o.raw)},
        "table": {
            "section": ".rodata",
            "section_offset": TABLE_OFFSET,
            "count_word_offset": COUNT_WORD_OFFSET,
            "count": ROW_COUNT,
            "stride": ROW_STRIDE,
            "live_rows": len(live),
            "empty_rows": len(empty),
        },
        "layout": {
            "class_id": 0x00,
            "alloc_handler": 0x08,
            "pre_handler": 0x10,
            "post_handler": 0x18,
            "flags": 0x20,
            "internal_class_id": 0x28,
            "free_handler": 0x30,
            "teardown_flags": 0x38,
        },
        "classes": live,
        "empty_rows": empty,
        "fallbacks": fallbacks,
    }
    return fixture


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("object")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    fixture = decode(pathlib.Path(args.object))
    pathlib.Path(args.out).write_text(json.dumps(fixture, indent=1) + "\n")
    print(
        f"{fixture['source']['sha256']}: {fixture['table']['live_rows']} live classes, "
        f"{fixture['table']['empty_rows']} empty rows, {len(fixture['fallbacks'])} fallbacks "
        f"-> {args.out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
