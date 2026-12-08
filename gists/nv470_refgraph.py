#!/usr/bin/env python3
"""Complete reference/call-graph model for nv-kernel.o_binary (470.256.02).

The object routes EVERY call/jmp through a relocation (rel32 always 0 on disk):
  - named-symbol relocations:  addend -4 for calls, target = sym.value + addend
  - section-relative (STT_SECTION, symtab idx 1..11): target = sec.vaddr + addend
For R_X86_64_PC32 the written value is S+A-P and next-IP is P+4, so the
effective target of ANY pc32 reloc is S+A+4.  For R_X86_64_32S/64 data
relocs the stored pointer target is S+A.

Usage: nv470_refgraph.py <sym> [<sym> ...]   -- list every reference to each symbol
       nv470_refgraph.py --census             -- live/dead census of _nv003[01]xx ctors
       nv470_refgraph.py --edges               -- dump all .text-internal call edges
"""
import bisect
import re
import struct
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / ".rea/nv470/extracted/kernel/nvidia/nv-kernel.o_binary"
d = BIN.read_bytes()

SYMTAB, SYMTAB_SZ = 0x1F733A0, 0x0F5388
STRTAB = 0x2068728
RELA = {  # name -> (file_off, size, n)
    ".rela.text": (0x20E3F50, 0x584688),
    ".rela.data": (0x26685D8, 0x11430),
    ".rela.rodata": (0x2679A08, 0x138588),
}
SECS = {  # name -> (vaddr, file_off, size)
    ".text": (0x0, 0x40, 0xA5B016),
    ".data": (0xA5B020, 0xA5B060, 0x6C120),
    ".rodata": (0x20, 0xAC71A0, 0x14AC1E4),
    ".gspfwhash-rodata": (0x0, 0xAC7180, 0x20),
    ".bss": (0x14AC220, None, 0x64EC0),
}
SEC_VADDR = {".text": 0x0, ".data": 0xA5B020, ".rodata": 0x20,
             ".gspfwhash-rodata": 0x0}

nsyms = SYMTAB_SZ // 24
syms = []  # idx -> (name, value, size, info, shndx)
for i in range(nsyms):
    off = SYMTAB + i * 24
    name, info, other, shndx, value, size = struct.unpack_from("<IBBHQQ", d, off)
    e = d.find(b"\0", STRTAB + name)
    syms.append((d[STRTAB + name:e].decode(errors="replace"),
                 value, size, info, shndx))

# function ranges for ownership
funcs = sorted((v, s, nm) for nm, v, s, info, sh in syms
               if (info & 0xF) == 2 and v < SECS[".text"][2])
fstarts = [f[0] for f in funcs]

def owner(addr):
    j = bisect.bisect_right(fstarts, addr) - 1
    if j >= 0 and funcs[j][0] <= addr < funcs[j][0] + funcs[j][1]:
        return funcs[j][2]
    return "?"

# section-symbol index -> section name (ELF: symtab[i] <-> section i)
SHndx2sec = {sh: nm for nm, sh in
             [(nm, i) for i, nm in enumerate(SECS)]}  # by section order below
# section header order from readelf: 1 .text 2 .rela.text 3 .data 4 .rela.data
# 5 .gspfwhash 6 .rodata 7 .rela.rodata 8 .bss 9 .symtab 10 .strtab 11 .shstrtab
SEC_HDR_ORDER = [None, ".text", None, ".data", None, ".gspfwhash-rodata",
                 ".rodata", None, ".bss", None, None, None]
def sec_of_symtab(i):
    if 1 <= i < len(SEC_HDR_ORDER) and SEC_HDR_ORDER[i]:
        return SEC_HDR_ORDER[i]
    return None

def parse_relocs():
    """yield (relsec, offset, symname, symvalue, type, addend, target_or_None)"""
    for rsec, (roff, rsz) in RELA.items():
        for i in range(rsz // 24):
            off = roff + i * 24
            o, info, addend = struct.unpack_from("<QQq", d, off)
            si = info >> 32
            typ = info & 0xFFFFFFFF
            if si < len(syms):
                nm, val, sz, sinfo, shndx = syms[si]
            else:
                nm, val, sinfo = "?", 0, 0
            ssec = sec_of_symtab(si)
            if ssec is not None:
                # section-relative: S = section vaddr
                S = SEC_VADDR[ssec]
                tname = f"{ssec}+{addend:#x}"
                tgt = S + addend + (4 if typ == 2 else 0)
            else:
                S = val
                tname = nm
                tgt = S + addend + (4 if typ == 2 else 0) if typ == 2 else S + addend
            yield rsec, o, tname, typ, addend, tgt

types_seen = defaultdict(int)
edges = []          # (container_func, target_addr, target_name, rsec, off, typ)
refs_to = defaultdict(list)      # target_name -> [(rsec, off, typ, container, tgtaddr)]
refs_by_addr = defaultdict(list)  # target address -> same tuple shape

for rsec, o, tname, typ, addend, tgt in parse_relocs():
    types_seen[(rsec, typ)] += 1
    if typ not in (1, 2, 0xB):
        continue
    cont = owner(o) if rsec == ".rela.text" else "-"
    if rsec == ".rela.text":
        edges.append((cont, tgt, tname, rsec, o, typ))
    rec = (rsec, o, typ, cont, tgt)
    refs_to[tname].append(rec)
    refs_by_addr[tgt].append(rec)

def sym_addr(nm):
    for n2, v, s, i, h in syms:
        if n2 == nm:
            return v
    return None

def refs_for(nm):
    """All references to a symbol: by name AND by computed target address
    (section-relative relocs carry no symbol name)."""
    out = []
    seen = set()
    for r in refs_to.get(nm, []):
        if id(r) not in seen:
            seen.add(id(r)); out.append(r)
    v = sym_addr(nm)
    if v is not None:
        for r in refs_by_addr.get(v, []):
            if id(r) not in seen:
                seen.add(id(r)); out.append(r)
    return out

mode = sys.argv[1] if len(sys.argv) > 1 else "--census"

if mode == "--types":
    for k, v in sorted(types_seen.items()):
        print(k, v)
elif mode == "--edges":
    for c, t, tn, rs, o, ty in edges:
        print(f"{c}\t{t:#x}\t{tn}\t{rs}\t{o:#x}\t{ty:#x}")
elif mode == "--census":
    ctor_re = re.compile(r"_nv003[01]\d{2}rm\Z")
    ctors = {nm: (v, s) for nm, v, s, info, sh in syms
             if ctor_re.match(nm) and (info & 0xF) == 2}
    live = {}
    for nm in ctors:
        rs = [r for r in refs_for(nm)
              if not (r[0] == ".rela.text" and r[3] == nm)]
        if rs:
            live[nm] = rs
    dead = sorted(set(ctors) - set(live))
    print(f"ctors: {len(ctors)}  live: {len(live)}  dead: {len(dead)}")
    for nm in sorted(live):
        srcs = sorted({r[3] for r in live[nm]})
        print(f"LIVE {nm}: {len(live[nm])} refs from {srcs}")
    print("DEAD:", " ".join(dead))
else:
    for nm in sys.argv[1:]:
        rs = refs_for(nm)
        ext = [r for r in rs if not (r[0] == ".rela.text" and r[3] == nm)]
        v = sym_addr(nm)
        print(f"== {nm} @ {v:#x}" if v is not None else f"== {nm} NOT FOUND")
        for rsec, o, typ, cont, tgt in ext:
            tn = {1: "64", 2: "PC32", 0xB: "32S"}.get(typ, hex(typ))
            print(f"   {rsec} off={o:#x} [{tn}] in {cont} -> target {tgt:#x}")
        print(f"   total external refs: {len(ext)}")