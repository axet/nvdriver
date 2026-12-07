#!/usr/bin/env python3
"""Find which functions read candidate FB-size registers, and whether they are LIVE.

Rebuilds the name-keyed reachability set (same model as liveness2.py), then streams
the cached objdump and reports, per candidate register offset, every enclosing
function that references it plus its liveness. This answers: "is there ANY live
function in 470 that reads a Kepler FB-size register?"
"""
import os
import re
import struct
import bisect
import sys
from collections import defaultdict, deque

# 470 REA workspace: $NV470_REA, else <repo>/.rea relative to this script's
# location (works from .rea/ or gists/). argv[1]/argv[2] override BIN/DIS.
_REA = os.environ.get(
    "NV470_REA",
    os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, ".rea")),
)
BIN = sys.argv[1] if len(sys.argv) > 1 else os.path.join(_REA, "nv470/extracted/kernel/nvidia/nv-kernel.o_binary")
DIS = sys.argv[2] if len(sys.argv) > 2 else os.path.join(_REA, "tmp/dis470.txt")
TEXT_LO, TEXT_HI = 0x0, 0xa5b016
FUNC, GLOBAL, WEAK = 2, 1, 2

# Candidate register offsets (absolute BAR0 / window offsets) tied to FB geometry.
CANDIDATES = {
    0x100CE0: "LOCAL_MEMORY_RANGE (Pascal 0x100ce0)",
    0x1183A4: "Ampere size 0x1183a4",
    0x100800: "mem config / FBP count 0x100800",
    0x22438: "PTOP NUM_FBPS 0x22438",
    0x2243C: "PTOP NUM_FBPAS 0x2243c",
    0x22430: "PTOP 0x22430",
    0x22434: "PTOP 0x22434",
    0x22440: "PTOP 0x22440",
    0x22444: "PTOP 0x22444",
    0x22448: "PTOP 0x22448",
    0x22458: "PTOP NUM_FBPAS_PER_FBP 0x22458",
    0x22554: "0x22554",
    0x100C00: "PFB cfg 0x100c00",
    0x100C04: "PFB cfg 0x100c04",
    0x11020C: "CSTATUS FBPA0 0x11020c",
    0x10F20C: "CSTATUS bcast 0x10f20c",
    0x10020C: "CSTATUS ? 0x10020c",
    0x11120C: "CSTATUS FBPA1 0x11120c",
}

data = open(BIN, "rb").read()
e_shoff = struct.unpack_from("<Q", data, 0x28)[0]
e_shentsize = struct.unpack_from("<H", data, 0x3a)[0]
e_shnum = struct.unpack_from("<H", data, 0x3c)[0]
e_shstrndx = struct.unpack_from("<H", data, 0x3e)[0]
secs = []
for i in range(e_shnum):
    off = e_shoff + i * e_shentsize
    name, typ, flags, addr, o, size, link, info, align, entsize = struct.unpack_from("<IIQQQQIIQQ", data, off)
    secs.append(dict(idx=i, nameoff=name, offset=o, size=size, link=link))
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
    st_value, st_size = struct.unpack_from("<QQ", data, o + 8)
    e = data.index(b"\x00", strt["offset"] + st_name)
    nm = data[strt["offset"] + st_name:e].decode()
    syms.append((nm, st_value, st_size, st_info & 0xf, (st_info >> 4) & 0xf))

a2n = {s[1]: s[0] for s in syms if s[3] == FUNC and TEXT_LO <= s[1] < TEXT_HI}
n2a = {s[0]: s[1] for s in syms if s[3] == FUNC}
funcbind = {s[0]: s[4] for s in syms if s[3] == FUNC}
funcs = sorted((s[1], s[2], s[0]) for s in syms if s[3] == FUNC and TEXT_LO <= s[1] < TEXT_HI)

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
    if nm and nm in n2a:
        return nm
    if (not nm) and addend in a2n:
        return a2n[addend]
    return None

addrs = [a for a, _, _ in funcs]
def enc(off):
    i = bisect.bisect_right(addrs, off) - 1
    if i < 0:
        return None
    a, sz, n = funcs[i]
    return n if a <= off < a + sz else None

out_e = defaultdict(set)
for (off, nm, addend) in parse_rela(".rela.text"):
    tgt = resolve_target(nm, addend)
    if tgt is not None:
        caller = enc(off)
        if caller:
            out_e[caller].add(tgt)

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
print(f"[i] reachable={len(reach)} of {len(funcs)}")

# Precompile one regex per candidate: objdump renders the offset as 0x<hex>.
pats = {}
for val, desc in CANDIDATES.items():
    hx = format(val, "x")
    # objdump renders immediates as 0x<hex>; memory offsets as 0x<hex>(
    pats[val] = re.compile(r"0x" + hx + r"(?![0-9a-f])", re.IGNORECASE)

hdr = re.compile(r"^([0-9a-f]{16}) <(.+)>:")
hits = defaultdict(list)  # val -> list of (func, addr, line)
cur_func = None
with open(DIS, "r", errors="replace") as f:
    for line in f:
        m = hdr.match(line)
        if m:
            cur_func = m.group(2)
            continue
        if cur_func is None:
            continue
        for val, pat in pats.items():
            if pat.search(line):
                hits[val].append((cur_func, line.strip()[:90]))
                break  # one candidate per line is enough for attribution

for val in sorted(CANDIDATES):
    desc = CANDIDATES[val]
    hs = hits.get(val, [])
    live_funcs = sorted({f for f, _ in hs if f in reach})
    dead_funcs = sorted({f for f, _ in hs if f not in reach})
    print(f"\n### {desc}  (total refs={len(hs)})")
    if live_funcs:
        print(f"  LIVE readers ({len(live_funcs)}):")
        for f in live_funcs:
            print(f"    [LIVE] {f}")
    else:
        print("  LIVE readers: NONE")
    if dead_funcs:
        print(f"  dead readers ({len(dead_funcs)}): {', '.join(dead_funcs[:10])}"
              + (" ..." if len(dead_funcs) > 10 else ""))