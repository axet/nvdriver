#!/usr/bin/env python3
"""Prove which PFB/FB registers the 470.256.02 per-chip HAL actually touches.

Input is the slot map produced by `gists/kepler_hal_slots.py` (the device/FB HAL
table that `_nv003073rm` installs for a given chip).  Everything else is derived
straight from the kernel object, so the result is reproducible without the
decompiler:

  * function table      -> `readelf -sW` STT_FUNC entries
  * direct call edges    -> `.rela.text` R_X86_64_PC32/PLT32 with an `_nv*` target
  * register immediates  -> `objdump -d` `$0x...` operands

Two reports:

1. `writes` — masked-write funnel call sites (`_nv035993rm`, `_nv035994rm`,
   `_nv033221rm`) whose 4th argument (`%ecx` for the SysV register window
   object) is a fixed PFB-aperture immediate.  This is the shortlist of HAL
   methods that write a *constant* PFB register.

2. `closure` — the set of functions reachable through direct calls from every
   installed slot, intersected with every function that materialises an
   immediate in the FBPA/MC aperture `[0x110000, 0x120000)`.  `0x11c100` is
   excluded: it is a chip-class bitmap shifted by the chipid, not an address
   (`bt %rdx,%rcx` / `0x11c100 >> chipid & 1` in several slots).

A chip whose closure intersection is empty never programs FBPA/MC itself; on
Kepler that state comes from VBIOS devinit.  This argument covers one HAL table
at a time, so it proves a *negative for that table*.  FBPA writes that do exist
elsewhere in 470 are a **ClockManager** table (`_nv003049rm`, class magic
`0xbcadd3`, `_nv015283rm` replays FBPA timing) and a control path installed by
`_nv003122rm` (`_nv009926rm`/`_nv009927rm`/`_nv009928rm` write the address
pairs `0x110040`/`0x110044` and `0x1103c0`/`0x1103c4`).  Pass those slot maps
too if you need the full picture.

Indirect (vtable) calls cannot be followed and are the documented limit of the
closure argument.

Usage:
    kepler_hal_pfb_census.py evidence/kepler-470/hal-slots-gk107-w0.txt
"""
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

BASE = str(Path(__file__).resolve().parent.parent)
BIN = f"{BASE}/.rea/nv470/extracted/kernel/nvidia/nv-kernel.o_binary"

PFB_LO, PFB_HI = 0x100000, 0x120000
FBPA_LO, FBPA_HI = 0x110000, 0x120000
CHIP_BITMAP = 0x11C100  # not a register; see module docstring
WRITE_FUNNELS = {"_nv035993rm", "_nv035994rm", "_nv033221rm"}

FUNC_RE = re.compile(
    r"\s*\d+:\s+([0-9a-f]+)\s+(\d+)\s+FUNC\s+\w+\s+\w+\s+\w+\s+(\S+)"
)
REL_RE = re.compile(
    r"^([0-9a-f]+)\s+\S+\s+R_X86_64_(PC32|PLT32)\s+[0-9a-f]+\s+(\S+)"
)
HDR_RE = re.compile(r"^([0-9a-f]+) <(\S+)>:")
SLOT_RE = re.compile(r"^(0x[0-9a-f]+) sz=8 .* va=0x[0-9a-f]+ (\S+)")
IMM_RE = re.compile(r"\$0x([0-9a-f]+)")


def symbol_table():
    out = subprocess.run(
        ["readelf", "-sW", BIN], capture_output=True, text=True, check=True
    ).stdout
    funcs = []
    for line in out.splitlines():
        m = FUNC_RE.match(line)
        if m and int(m.group(1), 16):
            funcs.append((int(m.group(1), 16), int(m.group(2)), m.group(3)))
    funcs.sort()
    return funcs


def call_edges(funcs):
    starts = [f[0] for f in funcs]
    import bisect

    def owner(addr):
        i = bisect.bisect_right(starts, addr) - 1
        return funcs[i][2] if i >= 0 else None

    out = subprocess.run(
        ["readelf", "-rW", BIN], capture_output=True, text=True, check=True
    ).stdout
    edges = defaultdict(set)
    funnel_sites = defaultdict(set)
    for line in out.splitlines():
        m = REL_RE.match(line.strip())
        if not m:
            continue
        field, kind, target = int(m.group(1), 16), m.group(2), m.group(3)
        # `e8 rel32` -> the relocation field starts one byte into the insn.
        call_at = field - 1
        if target in WRITE_FUNNELS:
            funnel_sites[owner(call_at)].add(call_at)
        if target.startswith("_nv"):
            caller = owner(call_at)
            if caller:
                edges[caller].add(target)
    return edges, funnel_sites


def disassembly():
    """Yield (owner, address, instruction text) for the whole .text."""
    out = subprocess.run(
        ["objdump", "-d", "--no-show-raw-insn", BIN],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    cur = None
    for line in out.splitlines():
        m = HDR_RE.match(line)
        if m:
            cur = m.group(2).split("+")[0]
            continue
        if cur is None or "\t" not in line:
            continue
        addr, insn = line.split("\t", 1)
        try:
            yield cur, int(addr.strip().rstrip(":"), 16), insn.strip()
        except ValueError:
            continue


def funnel_offset_args(funnel_sites):
    """Resolve the 4th argument (`%ecx`) of each masked-write funnel call.

    The SysV register-window object is argument 1 and the BAR0 offset is
    argument 4, so the offset is whatever `%ecx` held when the funnel was
    called.  Walk back to the nearest instruction that writes `%ecx` and take
    its immediate; anything else is a computed offset and is reported as None.
    """
    wanted = {(fn, addr) for fn, addrs in funnel_sites.items() for addr in addrs}
    body = defaultdict(list)
    for fn, addr, insn in disassembly():
        body[fn].append((addr, insn))
    out = {}
    for fn, addr in wanted:
        for back_addr, back in reversed(body[fn]):
            if back_addr >= addr:
                continue
            dest = back.rsplit(",", 1)[-1].strip()
            if dest != "%ecx":
                continue
            m = re.match(r"mov\s+\$0x([0-9a-f]+),%ecx$", back)
            out[(fn, addr)] = int(m.group(1), 16) if m else None
            break
        else:
            out[(fn, addr)] = None
    return out


def immediates_by_function(lo, hi, skip=()):
    hits = defaultdict(set)
    for fn, _addr, insn in disassembly():
        for m in IMM_RE.finditer(insn):
            v = int(m.group(1), 16)
            if lo <= v < hi and v not in skip:
                hits[fn].add(v)
    return hits


def slot_list(path):
    slots = []
    for line in open(path):
        m = SLOT_RE.match(line)
        if m:
            slots.append((m.group(1), m.group(2)))
    return slots


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    slots = slot_list(sys.argv[1])
    funcs = symbol_table()
    edges, funnels = call_edges(funcs)
    fbpa = immediates_by_function(FBPA_LO, FBPA_HI, skip=(CHIP_BITMAP,))

    print(f"# slots: {len(slots)}  functions: {len(funcs)}")

    print("\n# writes: installed slots that write a constant PFB register")
    offsets = funnel_offset_args(funnels)
    slot_names = {name for _, name in slots}
    by_fn = defaultdict(set)
    for (fn, _addr), value in offsets.items():
        if value is not None and PFB_LO <= value < PFB_HI and fn in slot_names:
            by_fn[fn].add(value)
    for off, name in slots:
        if name in by_fn:
            print(f"{off} {name} {sorted(hex(v) for v in by_fn[name])}")

    print("\n# closure: FBPA/MC immediates reachable from the installed slots")
    seen = {name for _, name in slots}
    front = set(seen)
    depth = 0
    while front:
        depth += 1
        nxt = set()
        for fn in front:
            nxt |= edges.get(fn, set())
        nxt -= seen
        if nxt & set(fbpa):
            print(f"  HIT at depth {depth}: {sorted(nxt & set(fbpa))}")
        seen |= nxt
        front = nxt
    print(f"  depth {depth}  functions {len(seen)}  hits {len(seen & set(fbpa))}")

    print("\n# functions with a real FBPA/MC immediate (not reachable above)")
    for fn in sorted(fbpa):
        if fn not in seen:
            print(f"  {fn} {sorted(hex(v) for v in fbpa[fn])}")


if __name__ == "__main__":
    main()
