#!/usr/bin/env python3
"""Emulate the 470.256.02 per-chip HAL constructor chain and dump its slots.

`_nv003073rm` (called once by `_nv002850rm`) plus its four sub-constructors
`_nv003074..77rm` install the device/memory-system HAL function-pointer table
for the chip identified by the chipinfo words `w10` (`chipinfo+0x10`), `w12`
(`chipinfo+0x12`) and `w14` (`chipinfo+0x14`).  The sub-constructors are *not*
stubbed here: they are where the chip-sensitive slots are written, and the
first version that stubbed them produced a table identical for GK107 and
GM107, which was the tell.

Usage:
    kepler_hal_slots.py [constructor [w10 [w12 [w14]]]]

`constructor` defaults to the device/FB HAL entry `_nv003073rm`; pass another
470 HAL install function to dump that table instead (e.g. `_nv003049rm`, the
ClockManager table, with `0x11 0 14` for GK107).

Chip words (REA.md B1.3/B1.6, `_nv003185rm`/`_nv003188rm`):
    GK107 arch 0x0e impl 7 -> w10 = 0x11, w14 = 14 (boot-identity family 0)
    GM107 arch 0x0f impl 7 -> w10 = 0x14
    GP107 arch 0x10 impl 7 -> w10 = 0x17

The object is relocated into Unicorn by tools/rmapi_binary_emulator.py, so
every `call rel32` / absolute fnptr reachable through the constructors is the
real callee.  Kernel-interface externals are stubbed to return 0; the
constructors only read chipinfo words and write the HAL table, so nothing in
this path needs a real fixture.

Output lines: `<slot-offset> sz=<store-size> <raw value> va=<.text offset>
<symbol>`.  A slot whose value is 0 is an explicitly cleared method.
"""
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import rmapi_binary_emulator as R  # noqa: E402
from unicorn import UC_HOOK_MEM_WRITE  # noqa: E402

BIN = ROOT / ".rea/nv470/extracted/kernel/nvidia/nv-kernel.o_binary"
R.ORIGINAL = BIN
R.DIGEST = hashlib.sha256(BIN.read_bytes()).hexdigest()

TARGET = sys.argv[1] if len(sys.argv) > 1 else "_nv003073rm"
W10 = int(sys.argv[2], 0) if len(sys.argv) > 2 else 0x11
W12 = int(sys.argv[3], 0) if len(sys.argv) > 3 else 0
W14 = int(sys.argv[4], 0) if len(sys.argv) > 4 else 14
LIMIT = 0x4000

emu = R.Emulator()
for name in list(emu.externals):
    if not name.startswith("__x86_indirect_thunk_"):
        emu.install(name, lambda args: 0)

hal = emu.allocate(LIMIT, fill=0)
gpu = emu.allocate(0x200, fill=0)
emu.cpu.mem_write(gpu + 0x10, W10.to_bytes(2, "little"))
emu.cpu.mem_write(gpu + 0x12, W12.to_bytes(2, "little"))
emu.cpu.mem_write(gpu + 0x14, W14.to_bytes(2, "little"))

writes = []


def on_write(uc, access, address, size, value, user):
    if hal <= address < hal + LIMIT:
        writes.append((address - hal, size, value))


emu.cpu.hook_add(UC_HOOK_MEM_WRITE, on_write)
print(f"# w10={W10:#x} w12={W12:#x} w14={W14:#x}")
rc = emu.call(TARGET, hal, gpu)
print(f"# {TARGET} rc={rc:#x} writes={len(writes)}")


def name_of(value):
    if value in emu.entry_names:
        return emu.entry_names[value]
    for name, address in emu.by_name.items():
        if address == value and not name.endswith(".cold"):
            return name
    return f"0x{value:x}"


last = {}
for offset, size, value in writes:
    last[offset] = (size, value)
for offset in sorted(last):
    size, value = last[offset]
    if size == 8 and 0x1000_0000 <= value < 0x2000_0000:
        va = f"va={value - 0x1000_0000:#x}"
        symbol = name_of(value)
    else:
        va = "va=0x0"
        symbol = "" if size != 8 else name_of(value)
    print(f"{offset:#06x} sz={size} {value:#x} {va} {symbol}")
