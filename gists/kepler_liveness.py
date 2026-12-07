#!/usr/bin/env python3
"""Reachability analysis for nv-kernel.o_binary (470.256.02), pure-Python ELF.

Builds a conservative call/reference graph from relocations and reports which
FUNC symbols are reachable from live roots.

Edge rule (per relocation in .rela.text):
  - if the reloc carries a symbol NAME that is a FUNC  -> edge enclosing(off) -> that FUNC
    (addend-independent; correct for R_X86_64_PC32/PLT32 calls whose addend is -4)
  - else if the symbol field is EMPTY and the ADDEND is a FUNC address
    -> edge enclosing(off) -> that FUNC
    (catches section-relative R_X86_64_32S stores of function pointers into HAL slots,
     e.g. `movq $imm32, 0x4d0(%rdi)` which emit an empty-symbol reloc with the address in the addend)

Roots:
  - GLOBAL / WEAK FUNC symbols in .text (exported interface)
  - any FUNC referenced by .rela.data / .rela.rodata (data tables / vtables)

A LOCAL FUNC with zero incoming edges is dead (no other TU can name it).

ELF st_info: low nibble = type (2=FUNC), high nibble = bind (0=LOCAL,1=GLOBAL,2=WEAK).
"""
import os
import struct, bisect, sys
from collections import defaultdict, deque

# 470 REA workspace: $NV470_REA, else <repo>/.rea relative to this script's
# location (works from .rea/ or gists/). argv[1] overrides BIN.
_REA = os.environ.get(
    "NV470_REA",
    os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, ".rea")),
)
BIN = sys.argv[1] if len(sys.argv) > 1 else os.path.join(_REA, "nv470/extracted/kernel/nvidia/nv-kernel.o_binary")
TEXT_LO, TEXT_HI = 0x0, 0xa5b016
FUNC, GLOBAL, WEAK = 2, 1, 2

data = open(BIN, "rb").read()
assert data[:4] == b"\x7fELF" and data[4] == 2
e_shoff = struct.unpack_from("<Q", data, 0x28)[0]
e_shentsize = struct.unpack_from("<H", data, 0x3a)[0]
e_shnum = struct.unpack_from("<H", data, 0x3c)[0]
e_shstrndx = struct.unpack_from("<H", data, 0x3e)[0]
secs = []
for i in range(e_shnum):
    off = e_shoff + i * e_shentsize
    name, typ, flags, addr, o, size, link, info, align, entsize = struct.unpack_from("<IIQQQQIIQQ", data, off)
    secs.append(dict(idx=i, nameoff=name, typ=typ, addr=addr, offset=o, size=size, link=link))
shstr = secs[e_shstrndx]
def sname(no):
    e = data.index(b"\x00", shstr["offset"] + no)
    return data[shstr["offset"] + no:e].decode()
for s in secs:
    s["sname"] = sname(s["nameoff"])
by = {s["sname"]: s for s in secs}

st = by[".symtab"]; strt = secs[st["link"]]; nsym = st["size"] // 24
syms = []
for i in range(nsym):
    o = st["offset"] + i * 24
    st_name, st_info = struct.unpack_from("<IB", data, o)
    st_other, st_shndx = struct.unpack_from("<BH", data, o + 4)
    st_value, st_size = struct.unpack_from("<QQ", data, o + 8)
    e = data.index(b"\x00", strt["offset"] + st_name)
    nm = data[strt["offset"] + st_name:e].decode()
    syms.append((nm, st_value, st_size, st_info & 0xf, (st_info >> 4) & 0xf, st_shndx))

a2n = {s[1]: s[0] for s in syms if s[3] == FUNC and TEXT_LO <= s[1] < TEXT_HI}
n2a = {s[0]: s[1] for s in syms if s[3] == FUNC}
funcbind = {s[0]: s[4] for s in syms if s[3] == FUNC}
funcs = sorted((s[1], s[2], s[0]) for s in syms if s[3] == FUNC and TEXT_LO <= s[1] < TEXT_HI)
addrs = [a for a, _, _ in funcs]
szmap = {n: sz for (_, sz, n) in funcs}

def enc(off):
    i = bisect.bisect_right(addrs, off) - 1
    if i < 0:
        return None
    a, sz, n = funcs[i]
    return n if a <= off < a + sz else None

def parse_rela(sec):
    s = by[sec]; out = []
    for i in range(s["size"] // 24):
        o = s["offset"] + i * 24
        r_off, r_info, r_add = struct.unpack_from("<QQq", data, o)
        symi = r_info >> 32
        nm = syms[symi][0] if symi < len(syms) else ""
        out.append((r_off, nm, r_add))
    return out

def resolve_target(nm, addend):
    # Returns the target FUNC *name* (graph is name-keyed throughout).
    if nm and nm in n2a:
        return nm
    if (not nm) and addend in a2n:
        return a2n[addend]
    return None

out_e = defaultdict(set); in_e = defaultdict(list)
n_text_relocs = 0
for (off, nm, addend) in parse_rela(".rela.text"):
    n_text_relocs += 1
    tgt = resolve_target(nm, addend)
    if tgt is not None:
        caller = enc(off)
        if caller:
            out_e[caller].add(tgt); in_e[tgt].append((caller, off, nm, addend))

data_roots = set()
for secname in (".rela.data", ".rela.rodata"):
    if secname in by:
        for (off, nm, addend) in parse_rela(secname):
            tgt = resolve_target(nm, addend)
            if tgt is not None:
                data_roots.add(tgt)

glob_roots = set(n for n in a2n.values() if funcbind.get(n) in (GLOBAL, WEAK))
roots = glob_roots | data_roots
reach = set(roots); dq = deque(roots)
while dq:
    fn = dq.popleft()
    for t in out_e.get(fn, ()):
        if t not in reach:
            reach.add(t); dq.append(t)

print(f"[i] FUNC in .text={len(funcs)}  .rela.text={n_text_relocs}  "
      f"global/weak roots={len(glob_roots)}  data-seeded={len(data_roots)}  reachable={len(reach)}")

def status(n):
    if n not in n2a:
        return "(nosym)"
    return "REACHABLE" if n in reach else "DEAD"

if len(sys.argv) > 2:
    for n in sys.argv[2:]:
        if n in n2a:
            print(f"{n:16s} @ {n2a[n]:#08x} size={szmap[n]:6d}  {status(n)}  in_edges={len(in_e.get(n, []))}")
            for (c, off, nm, add) in sorted(in_e.get(n, []), key=lambda x: x[1])[:8]:
                print(f"        <- {c} @ {off:#x} (sym={nm!r} add={add}) [{status(c)}]")
        else:
            print(f"{n:16s} (no symbol)")