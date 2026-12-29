#!/usr/bin/env python3
"""Extract the NVIDIA 340.108 GT216/Tesla chip-tuple table.

The 340 kernel object stores the table behind `_nv002443rm`: the first 8
bytes of that symbol precede 91 12-byte rows, each carrying
`(soc_combined, architecture, implementation)` u32 words.  GT216M
(`10de:0a29`) is the row `(0, 0x0a, 0x05)`, matching mbp62's observed
`PMC_BOOT_42 = 0x0a5a2309`.

Usage:
    extract_chip_tuples.py <nv-kernel.o> [--out chip-tuples.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import struct
import sys

from elftools.elf.elffile import ELFFile

SYMBOL = "_nv002443rm"
ROWS = 91
STRIDE = 12


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("object")
    ap.add_argument("--out", default="chip-tuples.json")
    args = ap.parse_args()
    raw = pathlib.Path(args.object).read_bytes()
    elf = ELFFile(pathlib.Path(args.object).open("rb"))
    symtab = elf.get_section_by_name(".symtab")
    sym = next(s for s in symtab.iter_symbols() if s.name == SYMBOL)
    ro = elf.get_section_by_name(".rodata")
    base = sym["st_value"] - ro["sh_addr"] + 8
    data = ro.data()
    rows = []
    for index in range(ROWS):
        soc, arch, impl = struct.unpack_from("<III", data, base + index * STRIDE)
        rows.append({
            "architecture": arch,
            "implementation": impl,
            "soc_combined": soc,
            "index": index,
        })
    fixture = {
        "symbol": SYMBOL + "+8",
        "section": ".rodata",
        "section_offset": base,
        "size": ROWS * STRIDE,
        "stride": STRIDE,
        "layout": "soc_combined u32 +0, architecture u32 +4, implementation u32 +8",
        "tuples": rows,
    }
    pathlib.Path(args.out).write_text(json.dumps(fixture, indent=1) + "\n")
    print(f"source {hashlib.sha256(raw).hexdigest()} -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
