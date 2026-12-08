#!/usr/bin/env python3
"""Read-only BAR0 dump of one PCI function through sysfs `resource0`.

No driver is unbound and no module is loaded: this only maps the device's
BAR0 read-only and reads the requested offsets. Used for the Kepler B3
question (does this GK107 enumerate SEC2, and does a Falcon answer at any of
the 0x84000..0x8a000 windows) without disturbing nouveau, the graphical
session, or the GPU's driver state.

Usage: kepler_bar0_read.py [bdf] [offset ...]
"""
import mmap
import os
import struct
import sys

DEFAULT = [
    # known-value controls (probe #5): PMC_BOOT_0, PTOP FBP count
    0x000000,
    0x02243C,
    # PTOP device-info enumeration, 0x22700..0x227fc
    *range(0x022700, 0x022800, 4),
    # Falcon CPUCTL at every 0x1000 window in 0x84000..0x8a000
    *range(0x084100, 0x08A101, 0x1000),
    # falcon windows already known to answer on this chip
    0x409100, 0x41A100, 0x10A100,
    # B2 verify words (470 MMU/L2 constant writes)
    0x100C80, 0x100CAC, 0x100CB0,
]


def main() -> int:
    bdf = sys.argv[1] if len(sys.argv) > 1 else "0000:01:00.0"
    offsets = [int(a, 16) for a in sys.argv[2:]] or DEFAULT
    path = f"/sys/bus/pci/devices/{bdf}/resource0"
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        size = os.fstat(fd).st_size
        if size < max(offsets) + 4:
            print(f"BAR0 too small: {size:#x}", file=sys.stderr)
            return 2
        win = mmap.mmap(fd, size, mmap.MAP_SHARED, mmap.PROT_READ)
        try:
            for off in offsets:
                print(f"{off:08x} {struct.unpack_from('<I', win, off)[0]:08x}")
        finally:
            win.close()
    finally:
        os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
