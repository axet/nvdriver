#!/usr/bin/env python3
"""Extract 340.108 allocation parameter metadata by emulating two RM functions.

`_nv008349rm` maps a class ID to its allocation-parameter size and whether
`pAllocParms` may be null.  `_nv015694rm` validates that gate and ORs its
class-specific allocation flag word at request +0x14.  Both are pure switch
functions, so execute them under Unicorn for every class ID appearing as an
immediate in either function (plus the classes in the exported-control
catalogue) and keep the classes that succeed.

The result is a committed GT216/340 resource-parameter fixture; no runtime
handler bodies are claimed.

Usage:
    extract_resource_metadata.py <nv-kernel.o> --out Tesla340ResourceParameters.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import struct
import sys
import warnings

from elftools.elf.elffile import ELFFile

ROOT = pathlib.Path(__file__).resolve().parents[3]
EXPECTED_SHA256 = "3f96873b00a2252fbb6610eb3ecc315ccc5b685a2fc7dd61a24a43ccac34b12e"
EXPECTED_CLASSES = 252
BASES = {
    ".text": 0x1000000,
    ".rodata": 0x4000000,
    ".rodata.str1.1": 0x5000000,
    ".rodata.str1.8": 0x5100000,
    ".data": 0x6000000,
    ".bss": 0x8000000,
}
STACK_BASE = 0x7000000
SCRATCH_BASE = 0x780000
SENTINEL = 0x7F0000


def require_unicorn():
    warnings.filterwarnings("ignore", category=UserWarning, module="unicorn")
    from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_PROT_ALL
    from unicorn import x86_const

    return Uc, UC_ARCH_X86, UC_MODE_64, UC_PROT_ALL, x86_const


def load_image(path: pathlib.Path):
    (Uc, UC_ARCH_X86, UC_MODE_64, UC_PROT_ALL, x86) = require_unicorn()
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != EXPECTED_SHA256:
        raise SystemExit(f"unexpected 340.108 nv-kernel.o SHA-256: {digest}")
    elf = ELFFile(path.open("rb"))
    sections = {s.name: s for s in elf.iter_sections()}
    sections_by_index = {i: s for i, s in enumerate(elf.iter_sections())}
    symtab = elf.get_section_by_name(".symtab")
    symbols = list(symtab.iter_symbols())

    uc = Uc(UC_ARCH_X86, UC_MODE_64)
    for name, base in BASES.items():
        section = sections.get(name)
        if section is None:
            continue
        size = max(1, section["sh_size"])
        uc.mem_map(base, (size + 0xFFF) & ~0xFFF, UC_PROT_ALL)
        if section["sh_type"] != "SHT_NOBITS":
            uc.mem_write(base, section.data())

    def target(sym):
        index = sym["st_shndx"]
        if isinstance(index, int) and index in sections_by_index:
            name = sections_by_index[index].name
            if name in BASES:
                return BASES[name] + sym["st_value"]
        return 0x1000

    for section in elf.iter_sections():
        if section["sh_type"] != "SHT_RELA":
            continue
        target_name = sections_by_index[section["sh_info"]].name
        if target_name not in BASES:
            continue
        base = BASES[target_name]
        for reloc in section.iter_relocations():
            typ = reloc["r_info_type"]
            sym = symbols[reloc["r_info_sym"]]
            place = base + reloc["r_offset"]
            value = target(sym) + reloc["r_addend"]
            if typ == 1:
                uc.mem_write(place, struct.pack("<Q", value & 0xFFFFFFFFFFFFFFFF))
            elif typ in (2, 4):
                delta = value - place
                if not -(1 << 31) <= delta < (1 << 31):
                    delta = ((delta + (1 << 31)) & 0xFFFFFFFF) - (1 << 31)
                uc.mem_write(place, struct.pack("<i", delta))
            elif typ in (10, 11):
                if not -(1 << 31) <= value < (1 << 31):
                    value = ((value + (1 << 31)) & 0xFFFFFFFF) - (1 << 31)
                uc.mem_write(place, struct.pack("<i", value))

    uc.mem_map(STACK_BASE, 0x100000, UC_PROT_ALL)
    uc.mem_map(SENTINEL, 0x1000, UC_PROT_ALL)
    uc.mem_map(SCRATCH_BASE, 0x10000, UC_PROT_ALL)

    def symbol_address(name: str) -> int:
        for sym in symbols:
            if sym.name == name:
                return target(sym)
        raise SystemExit(f"symbol not found: {name}")

    def call(address: int, args: list[int]) -> int:
        stack_top = STACK_BASE + 0xF0000
        uc.reg_write(x86.UC_X86_REG_RSP, stack_top - 0x1000)
        uc.mem_write(stack_top - 0x1000, struct.pack("<Q", SENTINEL))
        uc.reg_write(x86.UC_X86_REG_RBP, stack_top - 0x800)
        registers = [
            x86.UC_X86_REG_RDI,
            x86.UC_X86_REG_RSI,
            x86.UC_X86_REG_RDX,
            x86.UC_X86_REG_RCX,
            x86.UC_X86_REG_R8,
            x86.UC_X86_REG_R9,
        ]
        for reg, value in zip(registers, args):
            uc.reg_write(reg, value)
        uc.emu_start(address, SENTINEL, count=1_000_000)
        return uc.reg_read(x86.UC_X86_REG_RAX)

    return raw, digest, elf, symbols, sections_by_index, uc, symbol_address, call


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("object")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    obj = pathlib.Path(args.object)
    raw, digest, _elf, symbols, _sections, uc, address, call = load_image(obj)
    a83 = address("_nv008349rm")
    a56 = address("_nv015694rm")
    rows = []
    for cls in range(0x10000):
        out_addr = SCRATCH_BASE + 0x800
        flag_addr = SCRATCH_BASE + 0x900
        uc.mem_write(out_addr, b"\0" * 8)
        uc.mem_write(flag_addr, b"\0" * 4)
        status = call(a83, [out_addr, 0x1234_5678, flag_addr, cls]) & 0xFFFFFFFF
        if status != 0:
            continue
        size = struct.unpack("<I", uc.mem_read(out_addr, 4))[0]
        pointer_optional = uc.mem_read(flag_addr, 1)[0] != 0

        request = SCRATCH_BASE + 0x1000
        uc.mem_write(request, b"\0" * 64)
        uc.mem_write(request, struct.pack("<QQII", 0x1234_5678, SCRATCH_BASE + 0x1100, 0, 0))
        uc.mem_write(request + 24, b"\x01")
        request_status = call(a56, [request, cls]) & 0xFFFFFFFF
        _alloc, _next, out_size, flags = struct.unpack("<QQII", uc.mem_read(request, 24))
        if request_status != 0:
            continue
        if out_size != size:
            raise SystemExit(f"class {cls:#x}: size disagreement {size} vs {out_size}")
        rows.append({
            "class_id": cls,
            "allocation_parameter_size": size,
            "required": not pointer_optional,
            "alloc_flags": flags,
        })
    if len(rows) != EXPECTED_CLASSES:
        raise SystemExit(f"expected {EXPECTED_CLASSES} classes, got {len(rows)}")
    fixture = {
        "source": {"path": str(obj), "sha256": digest, "size": len(raw)},
        "emulated_functions": ["_nv008349rm", "_nv015694rm"],
        "count": len(rows),
        "classes": rows,
    }
    pathlib.Path(args.out).write_text(json.dumps(fixture, indent=1) + "\n")
    print(f"{digest}: {len(rows)} allocatable classes -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
