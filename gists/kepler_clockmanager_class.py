#!/usr/bin/env python3
"""Show that the one FBPA-writing HAL table in 470 belongs to ClockManager.

Three independent facts, all recomputable from the shipped kernel object:

1. The 105-slot table is built by `_nv003049rm`, whose constructor
   `_nv003468rm` allocates 0x2340 bytes, installs the default (stub) impl
   `_nv001709rm` and then runs the chip-gated install.
2. `_nv001709rm` starts with `{0x2340, 0xbcadd3}` (object size, class id).
   `0xbcadd3` is the ClockManager class id: the 580 first-open spine records
   `+0x2058 -> 0xbcadd3 -> ClockManager`
   (`analysis/closed-driver-580/first-open-spine.md`).  Its `+0x10` function
   is the 5-byte `return 0x56` stub `_nv003196rm`, i.e. this is the default
   implementation table, not the chip constructor.
3. The 105 slots' register immediates are dominated by the PLL apertures
   (`0x137xxx`, `0x132xxx`), and the only FBPA immediate is `_nv015283rm`'s
   `0x110000 | idx | desc->+0x10` table replay.

Usage:
    kepler_clockmanager_class.py            # print the proof
    kepler_clockmanager_class.py --write    # also refresh the evidence file
"""
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
BIN = BASE / ".rea/nv470/extracted/kernel/nvidia/nv-kernel.o_binary"
RODATA_FILE, RODATA_VADDR_BASE = 0xAC71A0, 0x20
SPINE = BASE / "analysis/closed-driver-580/first-open-spine.md"
SLOT_DUMP = BASE / "evidence/kepler-470/hal-slots-clockmanager-470.txt"
CLASS_DESC = 0x142D120  # st_value of _nv001709rm (section offset in .rodata)


def symbols():
    out = subprocess.run(["readelf", "-sW", str(BIN)], capture_output=True, text=True, check=True).stdout
    funcs, objs = {}, {}
    for line in out.splitlines():
        m = re.match(
            r"\s*\d+:\s+([0-9a-f]+)\s+(\d+)\s+(FUNC|OBJECT)\s+\w+\s+\w+\s+\w+\s+(\S+)", line
        )
        if m:
            (funcs if m.group(3) == "FUNC" else objs)[m.group(4)] = (int(m.group(1), 16), int(m.group(2)))
    return funcs, objs


def rodata(sec_off, n):
    data = BIN.read_bytes()
    start = RODATA_FILE + sec_off
    return data[start : start + n]


def slot_table():
    if not SLOT_DUMP.exists():
        subprocess.run(
            [
                str(BASE / ".rea/venv/bin/python"),
                str(BASE / "gists/kepler_hal_slots.py"),
                "_nv003049rm", "0x11", "0", "14",
            ],
            check=True,
            stdout=SLOT_DUMP.open("w"),
        )
    slots = []
    for line in SLOT_DUMP.read_text().splitlines():
        m = re.match(r"^(0x[0-9a-f]+) sz=8 .* va=0x[0-9a-f]+ (\S+)", line)
        if m:
            slots.append((m.group(1), m.group(2)))
    return slots


def register_histogram(slots, funcs):
    buckets, fbpa = Counter(), []
    for _off, name in slots:
        if name not in funcs:
            continue
        addr, size = funcs[name]
        txt = subprocess.run(
            ["objdump", "-d", f"--start-address={addr}", f"--stop-address={addr + size}", str(BIN)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        vals = {int(m, 16) for m in re.findall(r"\$0x([0-9a-f]{5,})", txt)}
        vals = {v for v in vals if 0x100000 <= v < 0x200000 or 0x200 <= v < 0x300}
        for v in vals:
            buckets[v >> 12 << 12] += 1
        if any(0x110000 <= v < 0x120000 and v != 0x11C100 for v in vals):
            fbpa.append((name, sorted(hex(v) for v in vals if 0x110000 <= v < 0x120000)))
    return buckets, fbpa


def main():
    funcs, _objs = symbols()
    desc = rodata(CLASS_DESC, 8)
    size, class_id = int.from_bytes(desc[:4], "little"), int.from_bytes(desc[4:], "little")
    ctor_addr, ctor_size = funcs["_nv003468rm"]
    ctor = subprocess.run(
        ["objdump", "-d", f"--start-address={ctor_addr}", f"--stop-address={ctor_addr + 0x40}", str(BIN)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    stub_addr, stub_size = funcs["_nv003196rm"]
    slots = slot_table()
    buckets, fbpa = register_histogram(slots, funcs)
    spine_row = [
        l for l in SPINE.read_text().splitlines() if "0xbcadd3" in l
    ]

    lines = [
        "# ClockManager identity of the 470 FBPA-writing HAL table",
        "",
        "Recomputed by `gists/kepler_clockmanager_class.py --write`.",
        "",
        f"* `_nv001709rm` (.rodata sec-offset {CLASS_DESC:#x}) = "
        f"{{size=0x{size:x}, class_id=0x{class_id:x}, ...}}",
        f"* default impl at +0x10 is `_nv003196rm` @0x{stub_addr:x} "
        f"({stub_size} bytes, `mov $0x56,%eax; ret` = NV_ERR_NOT_SUPPORTED)",
        f"* real constructor `_nv003468rm` @0x{ctor_addr:x} ({ctor_size:#x} bytes):",
        "",
        "```",
        *[l.split("\t", 1)[-1].strip() for l in ctor.splitlines() if "\t" in l][:14],
        "```",
        "",
        f"* 580 first-open spine, class id 0x{class_id:x}:",
        "",
        "```",
        *spine_row,
        "```",
        "",
        f"* 105-slot table `_nv003049rm`, register-immediate buckets:",
        "",
        "```",
        *[f"{base:#08x}  {count}" for base, count in sorted(buckets.items())],
        "```",
        "",
        "* FBPA-aperture writers in that table:",
        "",
        "```",
        *[f"{name} {vals}" for name, vals in fbpa],
        "```",
        "",
    ]
    text = "\n".join(lines)
    if "--write" in sys.argv:
        (BASE / "evidence/kepler-470/clockmanager-class-proof.txt").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
