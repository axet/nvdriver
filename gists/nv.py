#!/usr/bin/env python3
"""Reusable read-only REA helper for the closed NVIDIA kernel object.

No external deps (no pyelftools/capstone). Subcommands:

  sym  <obj> <name-substr>            resolve symbol address/size/section
  sec  <obj>                          list sections (name, vaddr, offset, size)
  read <obj> <vaddr> <len>            hex-dump bytes at a virtual address
  dis  <obj> <vaddr> <len>            objdump -d -Mintel over a virtual range
  search <obj> <hexbytes>             search for a byte pattern, print vaddrs
  reloc <obj> <section> <lo> <hi>     relocations into [lo,hi) of a section
  str  <obj> <substr>                 printable strings containing substr

vaddr -> file offset uses the section headers, so it works even when the
object is a relocatable .o with non-zero section vaddrs.

Usage examples:
  python3 gists/nv.py sym /tmp/opencode/nv470/.../nv-kernel.o_binary _nv023851rm
  python3 gists/nv.py dis /tmp/opencode/nv470/.../nv-kernel.o_binary 0x462840 0x80
  python3 gists/nv.py search /tmp/opencode/nv470/.../nv-kernel.o_binary 0c0a0000
"""
import struct
import subprocess
import sys


class Elf:
    def __init__(self, path):
        self.path = path
        self.d = open(path, "rb").read()
        d = self.d
        if d[:4] != b"\x7fELF":
            raise SystemExit("not an ELF file")
        if d[4] != 2:
            raise SystemExit("only ELF64 is supported")
        self.e_shoff = struct.unpack_from("<Q", d, 0x28)[0]
        self.e_shentsize = struct.unpack_from("<H", d, 0x3A)[0]
        self.e_shnum = struct.unpack_from("<H", d, 0x3C)[0]
        self.e_shstrndx = struct.unpack_from("<H", d, 0x3E)[0]
        self.secs = []
        for i in range(self.e_shnum):
            o = self.e_shoff + i * self.e_shentsize
            (name, typ, flags, addr, off, size, link, info, align, entsize) = (
                struct.unpack_from("<IIQQQQIIQQ", d, o)
            )
            self.secs.append(
                dict(name=name, typ=typ, flags=flags, addr=addr, off=off,
                     size=size, link=link, info=info, align=align, entsize=entsize)
            )
        stro = self.secs[self.e_shstrndx]
        for s in self.secs:
            s["sname"] = self.cstr(stro["off"] + s["name"])
        self.by_name = {s["sname"]: s for s in self.secs}

    def cstr(self, off):
        e = self.d.index(b"\0", off)
        return self.d[off:e].decode("latin1")

    def sec(self, name):
        return self.by_name[name]

    def syms(self):
        out = []
        for secname in (".symtab", ".dynsym"):
            st = self.by_name.get(secname)
            if not st:
                continue
            strtab = self.secs[st["link"]]
            for i in range(st["size"] // 24):
                name, info, other, shndx, value, size = struct.unpack_from(
                    "<IBBHQQ", self.d, st["off"] + i * 24)
                out.append(dict(
                    name=self.cstr(strtab["off"] + name), info=info,
                    typ=info & 0xF, bind=info >> 4, shndx=shndx,
                    value=value, size=size))
        return out

    def vaddr_to_off(self, vaddr):
        for s in self.secs:
            if s["addr"] and s["addr"] <= vaddr < s["addr"] + s["size"]:
                return s["off"] + (vaddr - s["addr"]), s
        # Section-relative fallback: treat vaddr as an offset in .text.
        t = self.by_name.get(".text")
        if t and t["off"] <= vaddr < t["off"] + t["size"]:
            return vaddr, t
        return None, None

    def off_to_vaddr(self, off):
        for s in self.secs:
            if s["off"] <= off < s["off"] + s["size"]:
                return s["addr"] + (off - s["off"]), s
        return None, None

    def relocs(self, secname):
        rn = ".rela" + secname if secname.startswith(".") else ".rela." + secname
        rs = self.by_name.get(rn)
        if not rs:
            rn = ".rel" + secname
            rs = self.by_name.get(rn)
        if not rs:
            return []
        out = []
        entsize = 24 if rn.startswith(".rela") else 16
        for i in range(rs["size"] // entsize):
            if entsize == 24:
                off, info, add = struct.unpack_from("<QQq", self.d, rs["off"] + i * 24)
            else:
                off, info = struct.unpack_from("<QQ", self.d, rs["off"] + i * 16)
                add = None
            out.append(dict(off=off, sym=info >> 32, typ=info & 0xFFFFFFFF, add=add))
        return out


def cmd_sym(path, substr):
    e = Elf(path)
    for s in e.syms():
        if substr in s["name"] and s["typ"] in (1, 2):  # OBJECT, FUNC
            sec = e.secs[s["shndx"]]["sname"] if s["shndx"] < len(e.secs) else "?"
            print(f"{s['value']:#014x} size={s['size']:#x} {sec:12s} {s['name']}")


def cmd_sec(path):
    e = Elf(path)
    for s in e.secs:
        print(f"{s['sname']:20s} vaddr={s['addr']:#012x} off={s['off']:#010x} size={s['size']:#x}")


def cmd_read(path, vaddr, length):
    e = Elf(path)
    off, s = e.vaddr_to_off(int(vaddr, 0))
    if off is None:
        raise SystemExit(f"vaddr {vaddr} not mapped")
    n = int(length, 0)
    data = e.d[off:off + n]
    for i in range(0, len(data), 16):
        chunk = data[i:i + 16]
        hexs = " ".join(f"{b:02x}" for b in chunk)
        print(f"{int(vaddr,0)+i:#014x}  {hexs}")


def cmd_dis(path, vaddr, length):
    a = int(vaddr, 0)
    n = int(length, 0)
    out = subprocess.run(
        ["objdump", "-d", "-Mintel", f"--start-address={a}",
         f"--stop-address={a + n}", path],
        capture_output=True, text=True).stdout
    lines = out.splitlines()
    started = False
    for ln in lines:
        if "Disassembly of section" in ln:
            started = True
            continue
        if started:
            print(ln)


def cmd_search(path, hexbytes):
    e = Elf(path)
    pat = bytes.fromhex(hexbytes.replace(" ", "").replace("0x", ""))
    i = 0
    hits = 0
    while True:
        i = e.d.find(pat, i)
        if i < 0:
            break
        v, s = e.off_to_vaddr(i)
        where = f"{s['sname']}+{v - s['addr']:#x}" if s else "?"
        print(f"off={i:#x} vaddr={v:#x} {where}")
        i += 1
        hits += 1
    if not hits:
        print("(no matches)")


def cmd_reloc(path, sec, lo, hi):
    e = Elf(path)
    lo, hi = int(lo, 0), int(hi, 0)
    symtab = e.syms()
    for r in e.relocs(sec):
        if lo <= r["off"] < hi:
            sym = symtab[r["sym"]]["name"] if r["sym"] < len(symtab) else "?"
            print(f"off={r['off']:#x} sym={sym} add={r['add']:#x} type={r['typ']:#x}")


def cmd_str(path, substr):
    e = Elf(path)
    cur = b""
    base = 0
    for i, b in enumerate(e.d):
        if 0x20 <= b < 0x7F:
            if not cur:
                base = i
            cur += bytes([b])
        else:
            if len(cur) >= 5 and substr.encode() in cur:
                v, _ = e.off_to_vaddr(base)
                print(f"{v:#x} {cur.decode('latin1')}")
            cur = b""


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd, rest = argv[1], argv[2:]
    if cmd == "sym":
        cmd_sym(*rest)
    elif cmd == "sec":
        cmd_sec(*rest)
    elif cmd == "read":
        cmd_read(*rest)
    elif cmd == "dis":
        cmd_dis(*rest)
    elif cmd == "search":
        cmd_search(*rest)
    elif cmd == "reloc":
        cmd_reloc(*rest)
    elif cmd == "str":
        cmd_str(*rest)
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
