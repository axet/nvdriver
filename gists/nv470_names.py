#!/usr/bin/env python3
"""Map descriptive 470.256.02 HAL names to their containing `.text` functions.

The 470 kernel object keeps per-chip HAL names such as
`busInitBar1_GK104` / `gmmuFmtInitLevels_GK104` as `.rodata` string literals.
Each such literal is referenced from `.text` (usually by the function that
carries the name, in its error path).  This tool joins those references to the
enclosing symbol so a function can be identified without guessing.

Usage:
  python3 gists/nv470_names.py [--suffix GK104] [--grep gmmu] [--write PATH]

Read-only: only reads the object and an optional `rel470.txt` relocation dump.
"""
import argparse
import bisect
import re
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path("/workspace")
DEFAULT_BIN = ROOT / ".rea/nv470/extracted/kernel/nvidia/nv-kernel.o_binary"
DEFAULT_REL = Path("/tmp/opencode/rel470.txt")

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{5,}$")


def sections(raw):
    """Return {name: (address, offset, size)} from readelf."""
    out = subprocess.run(
        ["readelf", "-SW", str(DEFAULT_BIN)], capture_output=True, text=True
    ).stdout
    result = {}
    for line in out.splitlines():
        m = re.match(
            r"\s*\[\s*\d+\]\s+(\S+)\s+\S+\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)",
            line,
        )
        if m:
            result[m.group(1)] = (int(m.group(2), 16), int(m.group(3), 16), int(m.group(4), 16))
    return result


def symbols():
    out = subprocess.run(
        ["nm", "-nS", str(DEFAULT_BIN)], capture_output=True, text=True
    ).stdout
    syms = []
    for line in out.splitlines():
        f = line.split()
        if len(f) >= 4 and f[2] in ("t", "T"):
            syms.append((int(f[0], 16), int(f[1], 16), f[3]))
    syms.sort()
    return syms


def relocations(path):
    rows = []
    sec = None
    with open(path) as stream:
        for line in stream:
            m = re.match(r"Relocation section '([^']+)'", line)
            if m:
                sec = m.group(1)
                continue
            f = line.split()
            if sec != ".rela.text" or len(f) < 6:
                continue
            try:
                off = int(f[0], 16)
            except ValueError:
                continue
            typ = next((t for t in f if t.startswith("R_X86_64")), None)
            if typ is None:
                continue
            idx = f.index(typ)
            target = f[idx + 2]
            # `symbol + addend` or `symbol - addend` or bare `symbol`.
            addend = "0"
            if "+" in f[idx + 3 :]:
                addend = f[-1]
            rows.append((off, target, addend, typ))
    return rows


def rodata_strings(data, addr, offset, size):
    """Yield (relative_offset, string) for every printable NUL-terminated run."""
    blob = data[offset : offset + size]
    start = None
    for i, byte in enumerate(blob):
        if 32 <= byte < 127:
            if start is None:
                start = i
        else:
            if byte == 0 and start is not None:
                text = blob[start:i].decode("ascii")
                if NAME_RE.match(text):
                    yield start, text
            start = None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", default=str(DEFAULT_BIN))
    ap.add_argument("--rel", default=str(DEFAULT_REL))
    ap.add_argument("--suffix", help="only names ending in _<suffix>")
    ap.add_argument("--grep", help="substring filter")
    ap.add_argument("--write", help="write `address name` lines here")
    args = ap.parse_args()

    binary = Path(args.bin)
    data = binary.read_bytes()
    sec = sections(data)
    raddr, roff, rsize = sec[".rodata"]
    syms = symbols()
    starts = [s[0] for s in syms]

    def containing(addr):
        pos = bisect.bisect_right(starts, addr) - 1
        if pos >= 0:
            start, size, name = syms[pos]
            if addr < start + max(size, 1):
                return start, name
        return None, None

    # rodata offset -> string
    by_off = {off: text for off, text in rodata_strings(data, raddr, roff, rsize)}

    # .text reloc -> rodata string
    hits = {}
    for off, target, addend, typ in relocations(args.rel):
        if target != ".rodata":
            continue
        try:
            rel = int(addend.rstrip(","), 16)
        except ValueError:
            continue
        text = by_off.get(rel)
        if text is None:
            continue
        start, sym = containing(off)
        if sym is None:
            continue
        hits.setdefault(text, set()).add((start, sym))

    items = []
    for text, owners in hits.items():
        if args.suffix and not text.endswith("_" + args.suffix):
            continue
        if args.grep and args.grep.lower() not in text.lower():
            continue
        for start, sym in sorted(owners):
            items.append((start, text, sym))
    items.sort()
    for start, text, sym in items:
        print(f"{start:#010x} {text} ({sym})")
    if args.write:
        with open(args.write, "w") as stream:
            for start, text, sym in items:
                stream.write(f"{start:#010x} {text} {sym}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
