# Kepler (GK107) REA evidence — NVIDIA 470.256.02 kernel object

The project baseline is 580.178.04, which drops Kepler entirely. Kepler behavior is
therefore ported from the last branch that supports it, 470.256.02. The port plan of
record (phases, gates, progress log) is [`PORT-PLAN.md`](PORT-PLAN.md); this file keeps
the raw findings. All addresses are section-relative virtual addresses of `.text` in:

`/tmp/opencode/nv470/extracted/kernel/nvidia/nv-kernel.o_binary`

- source: `NVIDIA-Linux-x86_64-470.256.02`
- sha256: `d6451862deb695bb0447f3b7cd6268f73e81168c10e2c10597ff3fa01349b1de`
- `.text` vaddr `0x40`, length `0xa5b016`
- `.rodata` vaddr `0x20`, file offset `0xac71a0`

Helper used for these reads: [`gists/nv.py`](../../gists/nv.py).

## Chip identity / HAL slot

- `PMC_BOOT_42` arch `0x0e`, impl `0x07` => GK107.
- The 470 chip table (113 x 12-byte entries) lives at file offset `0xadd920`.
  The 580 table uses the same 113-slot layout but zeroes the Kepler slots.
- GK107 entry resolves to HAL index `0x11` (17).

## Class IDs present in 470 `.text`

| class | engine |
|---|---|
| `0xa097` | KEPLER_3D (GR) — `_nv023851rm` (`0x462840`) loads the default class `0xa097` before scanning its 20 x `0x18` per-chip table |
| `0xa0c0` | KEPLER_COMPUTE_A |
| `0xa06f` | KEPLER_CHANNEL_GPFIFO_A |
| `0xa06c` | KEPLER_CHANNEL_GROUP_A |
| `0xa0b5` | KEPLER_DMA_COPY_A |
| `0xa140` | KEPLER_INLINE_TO_MEMORY_B |

Corroborated by the repo's own `profile/*/class_db.rs` and `fifo.md`
(`0xa06c KEPLER_CHANNEL_GROUP_A`, `0xa06f` GPFIFO methods).

## Display classes (`_nv028833rm` @ `0x1ed160`)

Maps a display channel class to a channel kind:

| class | kind |
|---|---|
| `0x917a` | 0 (cursor imm) |
| `0x917b` | 1 (window imm) |
| `0x917c`, `0x927c` | 2 (window) |
| `0x917d`, `0x927d`, `0x947d`, `0x957d`, `0x977d`, `0x987d`, `0xc37d`, `0xc57d`, `0xc67d` | 3 (core channel) |
| `0x917e` | 4 (overlay) |
| `0x9878`, `0xc378`, `0xc678` | 5 |
| `0xc37b`, `0xc57b`, `0xc67b` | 6 |
| `0xc37e`, `0xc57e`, `0xc67e` | 7 |

`0x917d` is the generic/base EVO core-channel class (paired with Maxwell1 `0x947d`),
so Kepler (EVO display, pre-NVDisplay) uses the base EVO channel classes.
The 470 binary also contains `dispAllocChannel_v02_01` / `dispAllocChannel_v03_00`,
i.e. Kepler is on the EVO (`v02_01`) display path, not NVDisplay (`v03_00`).

## Media / video classes

`cmp ebx,...` sequences around `0xbaf90` reference `0xa0b0`, `0xb0b0`, `0xb6b0`,
`0xd0b7`; `0xa0b0000` is loaded as an engine/class descriptor in `_nv...` paths at
`.text` `0x23fc88`, `0x29dc78`, `0x3273c1`. Exact per-Kepler NVDEC/NVENC class
assignment is **not yet confirmed** from this table and is left gated.

## VRAM sizing registers — Phase A1 resolution (2026-12-07)

**Decisive negative result: 470.256.02 contains no live code path that sizes
GK107 framebuffer VRAM from a framebuffer register or a chip-table field.**
Every candidate has been eliminated by REA (addresses are `.text` vaddrs;
liveness per the corrected name-keyed model, `gists/kepler_liveness.py`,
16095/38815 FUNC reachable):

1. **The FB-HAL size slots are `NOT_SUPPORTED` stubs on GK107.** In the FB HAL
   constructor `_nv003073rm` @ `0x884390`, the GK107 (class-0 / bit-17,
   `1<<17 & 0x1ffb8000 != 0`) path installs:
   - slot `0xdb8` ← `_nv030112rm` @ `0x883480` — 2 bytes, `f3 c3` (`repz ret`),
     an empty no-op;
   - slot `0x12e0` ← `_nv030599rm` @ `0x882940` — 6-byte stub
     `mov $0x56,%eax; ret` (`NV_ERR_NOT_SUPPORTED`);
   - slot `0x12e8` ← `_nv030507rm` @ `0x882950` — the same 6-byte `0x56` stub.

   (An earlier revision of this note recorded slot `0x12e8` as `NULL`; the
   disassembly shows the `_nv030507rm` stub. Both size slots exist but refuse.)
   The real size readers `_nv030509rm` (`0x100ce0`) @ `0x3605f0` and
   `_nv030508rm` (`0x1183a4`) @ `0x36a020` are installed **only** on the
   class-1 (`chipinfo index >= 32`) path, never for GK107 (`0x11 >> 5 == 0`).
   Silicon agrees: both registers read the unimplemented sentinel
   (`0xbadf1000`/`0xbadf1100`, probe #1).

2. **No CSTATUS reads exist at all.** The immediates `0x10020c`, `0x10f20c`,
   `0x11020c`, `0x11120c` have **zero** references in `.text`, live or dead
   (verified by streaming the full objdump and attributing every hit to its
   enclosing function — `gists/kepler_live_size_readers.py`). Kepler sizing is
   therefore not a Maxwell-style immediate CSTATUS sum; the 580
   `_nv043986rm`/`_nv043987rm` path in `src/nvidia/src/mmu/vram.rs` does not
   carry over.

3. **The CSTATUS-summing family is dead code.** `_nv029763rm` (reads `0x100800`
   enable/flags `&0xf`/`&0x10`, iterates enabled FBPA bits, reads CSTATUS via an
   offset callback `(p+0x1f18)->0x1b8` at `0x20c`, masks `0x1ffff` MiB, sums,
   writes `param_2+0x588` bytes / `+0x590` MiB, per-FB layout `+0x5b8..0x630`)
   and its whole caller/callee tree — `_nv003072/74/75/76/79rm`, `_nv003116rm`,
   `_nv003143rm`, `_nv029470/425rm`, `_nv030952rm`, `_nv022908/9rm`,
   `_nv025365rm`, `_nv023896rm`, `_nv024939rm`, `_nv025363/64rm` — have **0
   in-edges**. The four leading `_nv003074-077rm` "calls" at the top of
   `_nv003073rm`'s decompile are Ghidra mislabels (rel32=0). Do not port any of
   these as the sizing path.

4. **The live `0x100ce0`/`0x100800` readers configure; they do not size.**
   `_nv031115rm` @ `0x359480` reads `0x100ce0`, compares its partition
   bitfields against cached state (`OBJMEM+0x8a8/0x8ac/0x8b0/0x8b4/0x8b8/0x8bc`)
   and either raises `_nv032177rm(0xededd73,0x6a40000)` or writes the register
   back — a sync/validate handler. `_nv030055rm` reads `0x100800`, sets/clears
   bit 24 from `OBJMEM+0x9910`, writes it back (mirroring to `0x17e27c`) — an
   enable toggle. Neither returns a size. (`_nv004970rm`, also listed against
   `0x100800`, is a Ghidra bad-data mislabel.)

5. **The "live `0x20c` lead" was a false positive.** `_nv038610rm` @ `0x448450`
   and `_nv038609rm` @ `0x448720` (both installed by `_nv003183rm`) are
   **display/EDID** functions: they parse EDID (`_nv021440`–`_nv021443rm`), set
   display modes (`_nv021778rm`), and branch on `0xed4`/`0x1a286` (display
   timings). Their `0x20c` hits are struct-field offsets off frame pointers, not
   BAR0 CSTATUS; every `0x20c(%r…)` memory reference in live code is a struct
   field.

6. **The chip table carries no size.** The 470 chip table (file off `0xadd920`,
   in `.rodata`, 113 × 12-byte rows) is `{class, chip_impl, 0}`; rows 15–17 are
   class `0x0e` with impl `0x04/0x06/0x07` (GK104/GK110/GK107). No size field.

7. **The only live memory-geometry readers are PTOP config.** `_nv013924rm`,
   `_nv013855rm`, `_nv003093rm` read PTOP `0x22430/0x22434/0x22438/0x22448`
   through `_nv035988rm`, mask `[4:0]` (`0x1f`), and pass counts/product to a
   callback — framebuffer *partitioning* configuration, not a total-size query.

**Consequence.** 470 does not learn GK107's framebuffer size from any register
or static table reachable in the kernel object; its size must come from a
non-register source published at boot (devinit / VBIOS memory-install), which is
not REA-traceable as a register read. The hardware *does* expose the size on
silicon — probe #1 read broadcast `CSTATUS 0x10f20c` = FBPA0 `0x11020c` =
`0x400`, with PTOP `0x22438`/`0x2243c` = 2 — so a hardware-verified Kepler
sizing arm is feasible, but it would match 470's *effective* size, not a 470
register sequence. That is a decision point for `PORT-PLAN.md` Phase A (exact
devinit/VBIOS parity vs hardware-verified CSTATUS), not something to guess.

## Admission (580.178.04 baseline)

- The 580.178.04 `LEGACY` blacklist marks every 470-era Kepler device with
  `branch: 8`; `hardware::pci_admitted` normally rejects those rows.
- 580 `CHIPS` zeroes the Kepler slots, so the generated 580 chip table cannot
  identify a GK107. `hardware::KEPLER_PRODUCTS` admits the 22 `GK107M` device IDs
  (names from `pci.ids`) explicitly, ahead of the blacklist check, and is the
  single source of truth for Kepler admission, product naming and the probe
  gate.
- PCI probe therefore needs two independent gates to agree before it admits a
  Kepler part: the PCI ID (`hardware::is_kepler_device`) and the
  `(boot42 arch 0x0e, impl 0x04/0x06/0x07)` tuple resolving to
  `ArchFamily::Kepler` via the 470 chip table. The 580 `CHIPS` gate stays
  unchanged for every other family.

## Live probe #1 — GK107M `10de:0fe9` (2026-12-07) `[O]`

First read-only on-silicon probe with `nvidia_rs.ko` (container build, sha256
`d937bcbc…8b22`), `pci_target=0000:01:00.0 bringup=0 runtime_engines=0
hardware_inventory=1`. Procedure: `multi-user.target`, `nouveau` unbound from
the boot-VGA GPU (no graphical session), `nvidia_rs` bound explicitly, one
`open()` (returns `-EOPNOTSUPP` before any write), then `nouveau` rebound. No
hang, taint unchanged, no `D`-state tasks. Full log:
[`live-probe-1.log`](live-probe-1.log); script:
[`gists/kepler_live_probe.sh`](../../gists/kepler_live_probe.sh).

Identity confirmed from silicon:

| offset | value | meaning |
|---|---|---|
| `0x000000` | `0x0e7290a2` | `PMC_BOOT_0`: arch `0x0e`, impl `0x07` = GK107 |
| `0x000004` | `0x00000000` | `PMC_BOOT_1` |
| `0x000a00` | (read during probe) | `PMC_BOOT_42` — arch/impl matched, so `0xa00` is correct for Kepler |
| `0x000200` | `0xfc37b1ff` | `PMC_ENABLE` |
| `0x009400` | `0x54d5d960`, then increments | `PTIMER` runs, so BAR0 access is live |

Memory-size / topology reads:

| offset | value | note |
|---|---|---|
| `0x100ce0` | `0xbadf1000` | unimplemented on GK107; corroborates that `_nv030509rm` is not used |
| `0x1183a4` | `0xbadf1100` | unimplemented on GK107; corroborates that `_nv030508rm` is not used |
| `0x10f20c` | `0x00000400` | broadcast FBPA `CSTATUS` |
| `0x11020c` | `0x00000400` | FBPA0 `CSTATUS` |
| `0x110210` | `0x80007777` | next word after `CSTATUS` |
| `0x110218` | `0x01001101` | next word after `CSTATUS` |
| `0x22438` | `0x00000002` | PTOP scalar (FBP count candidate) |
| `0x2243c`..`0x22448` | `2,4,3,4` | PTOP scalar block |
| `0x22540`..`0x2255c` | all `0` | includes `0x22554` FBPA override bitmap |
| `0x100c00` | `0xfff00000` | FB geometry candidate |
| `0x100c10` | `0x00fecef0` | FB geometry candidate |
| `0x100c18` | `0x80800000` | FB geometry candidate |

The `0x400` `CSTATUS` is *not* yet converted to bytes: the repo's Maxwell
conversion has to be re-verified for Kepler before `read_vram_bytes_for_family`
returns anything.

Falcon control registers (before any boot):

| offset | value | engine |
|---|---|---|
| `0x10a100` | `0x00000020` | PMU `FALCON_CPUCTL` |
| `0x409100` | `0x00000010` | FECS `FALCON_CPUCTL` |
| `0x41a100` | `0x00000010` | GPCCS `FALCON_CPUCTL` |
| `0x087100` | `0xbadf1100` | SEC2 address is **wrong for GK107** |

Offset `0xa8..0xb4`, `0x21c00..0x21c1c` also read `0xbad0011f`/`0xbadf1000`.
`0xa8` is therefore not `PMC_BOOT_42` (that is `0xa00`), and the Maxwell fuse
block at `0x21c00` does not exist on GK107. The `0xbad…` family is the GPU's
unimplemented-register sentinel, not a data value.

## Live probe #2 — GK107M sizing-path discovery (2026-12-08) `[O]`

Second read-only probe (module sha256 `e4d3b8bd1d713a35…`, container build,
`hardware_inventory=1`), same detached procedure and safety net as probe #1
(script: [`gists/kepler_live_probe2.sh`](../../gists/kepler_live_probe2.sh);
full log: [`live-probe-2.log`](live-probe-2.log)). Purpose: dump *every*
candidate size source so silicon picks the path reproducing the card's known
physical 2 GiB (MacBook Pro 15" Late 2013, A1398, GT 750M = GK107M, 2 GB) —
no mechanism chosen a priori.

New reads: `0x100800`, the FBPA1 unit window `0x111200..0x11122c`, and a
strided sweep of `+0x20c` across every 0x1000-aligned unit page of the PFB
aperture (`0x10020c..0x11f20c`, 32 reads) — this *measures* the per-FBPA
stride instead of assuming Maxwell's layout.

### Strided sweep — decisive

| offset | value | interpretation |
|---|---|---|
| `0x10020c` | `0xbadf1100` | FBP-level `CSTATUS` unimplemented → the "FBP × count" variant dies |
| `0x10f20c` | `0x00000400` | broadcast CSTATUS — stable across probes #1/#2 |
| `0x11020c` | `0x00000400` | FBPA0 CSTATUS = 1024 MiB |
| `0x11120c` | `0x00000400` | **FBPA1 CSTATUS = 1024 MiB** — Maxwell stride `((0x110+i)<<12)+0x20c` confirmed on GK107 |
| `0x11220c` | `0xbadf2012` | FBPA2 unimplemented → the aperture truly ends at two partitions |
| `0x11d20c`/`0x11e20c`/`0x11f20c` | `0x00000400` | identity unknown (below); outside the PTOP count range, excluded from the sum |

The FBPA1 window `0x111200..0x11122c` is a fully live block with
*per-partition distinct* values (`0x111210` = `0x80002626` vs FBPA0's
`0x80006666`), so `0x11120c` is a real partition CSTATUS, not an aliasing
artifact. Other words: `0x111200`=`0x028f9800`, `0x111204`=`0x02669000`,
`0x111208`=`0xbadf1000` (hole), `0x111218`=`0x01001101` (shared with FBPA0),
`0x11121c`=`0x00000001`.

Other candidates: `0x100800` = `0x00000002` (the config word `_nv030055rm`
RMWs at bit 24 — not a size); `0x100ce0`/`0x1183a4`/`0x21c14` re-confirmed
dead (`0xbadf1000`/`0xbadf1100`/`0xbadf1000`); `0x100c10` changed between
probes (`0x00fecef0` → `0x00ff5ff0`) — a dynamic status word, not geometry.

### Winning path (measured)

```
size = Σ_{i=0..PTOP NUM_FBPAS-1}  CSTATUS(((0x110+i)<<12)+0x20c) & 0x1ffff  [MiB] << 20
     = (0x400 + 0x400) MiB = 2048 MiB = 0x80000000 = 2 GiB
```

`PTOP 0x2243c` (NUM_FBPAS) = 2 is the enable source: GK107 has no fuse block
(`0x21c00..` all `0xbadf1000`), and the hardware's own topology count matches
the implemented aperture exactly (FBPA2 is `0xbadf2012`). The sum reproduces
the card's physical 2 GiB; every other register candidate is either
unimplemented or not a size. This is the hardware-verified Kepler arm: it
matches 470's *effective* size, not a 470 register sequence (470 contains
zero references to any of these CSTATUS offsets — Phase A1).

Bits `[31:17]` of the observed CSTATUS values are zero, so the `[16:0]` MiB
mask (Maxwell `_nv045583rm` format) is not exercised above bit 16 on this
card; the 64 MiB..4 TiB plausibility gate is the backstop against a
mis-decode.

### Open curiosity (non-blocking)

`0x11d20c`/`0x11e20c`/`0x11f20c` also read `0x400`. 470 has zero register
references to these offsets (the single `11d20c` objdump hit is the
instruction's own address inside `_nv038733rm`). They lie outside
`[0, NUM_FBPAS)` and cannot affect the sum; identity unresolved. Only worth a
window dump if a future chip shows different topology behaviour.

## Live probe #3 — GK107M sizing arm verified end-to-end (2026-12-08) `[O]`

Third read-only probe (module sha256 `1c4d8545…`, container build,
`hardware_inventory=1`), same detached procedure and safety net as probes
#1/#2 (script: [`gists/kepler_live_probe3.sh`](../../gists/kepler_live_probe3.sh);
full log: [`live-probe-3.log`](live-probe-3.log)). Purpose: run the
implemented `read_kepler_fb_bytes` arm (Phase A2) end-to-end on the first-open
refusal path and confirm the *computed* size — not just the raw registers — is
the card's physical 2 GiB.

Result — the sizing arm logged, via bring-up notes `0x4c470009`/`0x4c47000a`
(low/high 32-bit halves):

```
bringup note 4c470009 80000000   ← VRAM low  = 0x80000000
bringup note 4c47000a 00000000   ← VRAM high = 0x00000000
                                = 0x00000000_80000000 = 2 GiB
```

The arm reproduces the probe-#2 hand-computation exactly: Σ over the two
PTOP-counted FBPAs of `CSTATUS & 0x1ffff` MiB = `0x400 + 0x400` = 2048 MiB.
The inventory in the same open re-read the identical size words
(`0x11020c`=`0x400`, `0x11120c`=`0x400`, `0x2243c`=2, `0x11220c`=`0xbadf2012`)
and the same dead candidates (`0x10020c`/`0x100ce0`/`0x1183a4`/`0x21c14` all
`0xbad…`). The first open still returned errno 95 (`ENOTSUP`) — the sizing is
a read-only diagnostic on the refusal path and did not change the refusal.
Cleanup was clean (final driver nouveau, taint unchanged at the 12801
baseline, no D-state tasks).

The volatile status words drifted again vs probe #2 (`0x110210`:
`0x80006666`→`0x80007171`, `0x111210`: `0x80002626`→`0x80002c2c`),
re-confirming they are dynamic status bits, while the `CSTATUS` size words
stayed stable at `0x400` across all three probes. **Phase A is complete:**
the Kepler FB sizing path is measured on silicon (probe #2), implemented and
unit-tested against the measured values (Phase A2/A3), and verified
end-to-end on the real card (probe #3).

## Phase B1 — PMC/intr-init REA (in progress, 2026-12-08) `[A]`/`[D]`

Static analysis of the 470.256.02 boot path per `PORT-PLAN.md` B1. Evidence
tags per repo convention: `[A]` static analysis, `[D]` decompiled code,
`[O]` observed on original hardware (none in this section yet).

### B1.1 Liveness — the dedicated PMC/INTR HAL cluster is dead in 470

`[A]` The `_nv003108rm`/`_nv003109rm` PMC/INTR HAL-constructor cluster and
everything it installs has **zero incoming edges and is not data-seeded** —
DEAD in 470, excluded from all B1 analysis. Of the 50 functions that touch
PMC-adjacent offsets (`0x140`/`0x144`/`0x200`/`0xa00`…), only the 19
REACHABLE ones are B1 candidates: `.rea/tmp/b1_liveness.txt`
(model: [`gists/kepler_liveness.py`](../../gists/kepler_liveness.py),
name-keyed; FUNC relocs matched by symbol name, addend only when the symbol
is empty).

### B1.2 Write sites — no direct BAR0 PMC writes exist in live 470 code

`[A]`/`[D]` Every register access in live code goes through the thunk idiom:
`mov $offset,%edx` + `call __x86_indirect_thunk_rax` (retpoline), vtable
dispatch through an object's function-pointer table (e.g.
`mov (%rdi),%rax; mov 0x10(%rax),%rax`). Direct `os_io_*_dword` relocations
are nearly absent; the one direct primitive found is the `_nv033145rm`
bounds-checked window read. Symbol/relocation scanning alone therefore cannot
find register-touching init code — the workflow is `%edx`-offset scan +
liveness + decompile. Write-site classifier: `.rea/tmp/b1_writesites.py`
(bounds each function by objdump function-header lines; symbol sizes in this
binary overlap and are unreliable — the awk-range caution applies: a range
whose end is not an instruction start dumps to EOF).

One concrete primitive shape identified but not yet resolved: `_nv018218rm`'s
INTR sites (0x2babff/0x2bac52) dispatch via `[rsi+0x16d8]` → vtable slot
0x10 → `__x86_indirect_thunk_rax`; register offset in `%edx` (`0x140`/`0x144`),
value in `%ecx`/`%r8d`, ctx in `%r12`. The concrete BAR0 write function
behind that slot is still unidentified.

### B1.3 Slot-0x13d8 dispatch tree (in the `_nv003093rm` HAL ctor)

`[D]` The HAL ctor `_nv003093rm` (0x25240 bytes) installs a per-chip handler
at `obj->0x13d8` from a flattened multi-branch switch keyed on two chipinfo
u16 words: `w10 = chipinfo->0x10` (family branch `w10>>5`, chip bit
`1<<(w10&0x1f)`) and `w14 = chipinfo->0x14` (second shift byte). Handlers:

| Handler | Address / size | Install-guard: required `w14` (bit of `1<<w14`) | Writes |
|---|---|---|---|
| `_nv018218rm` | 0x2b8540 / 14,768 B | 4–9 | INTR_EN_0/1 (0x140/0x144) only |
| `_nv018219rm` | 0x2f7820 / 9,280 B | 11–12 | PMC_ENABLE (0x200) ×2 + INTR_EN (2 `lea` sites) |
| `_nv018217rm` | (third arm of the tree) | 1–3, 10, 14† | — |

† `_nv018217rm`'s `w14=14`/`w14=10` arms are additionally gated on `uVar7` bits
19/10; GK107's chip bit is bit 17, so those arms are unreachable for GK107 (see
resolution below). The `uVar7` (`w10`) masks `0xe/0x30/0x3e000/0x23e00000` only
select *which branch is entered* — they are **not** install guards; every `goto`
that reaches an install label is gated by a self-contained `1<<(w14&0x1f)` bit
test (enumerated exhaustively below).

`_nv018218rm` head: per-vector loop over `param_2+0x1a18` interrupt objects
calling `[obj+0x1d0](obj+0x1d0, i)`, with error accumulation in the global
`_nv000415rm` `{count, last_index}`; ≥2 errors → `_nv032177rm(0xeb0cb43,…)`
assert-log. Other installers of slot-family handlers (via `R_X86_64_32S`
relocs — the "seeds" are relocation targets, not raw data):
`_nv002084rm`→`_nv018440rm` @0x7f19b5, `_nv003054rm`→`_nv024632/33rm`
@0x8da810/0x8dabff, `_nv003073rm`→`_nv031054rm` @0x888145,
`_nv003048rm`→`_nv015170rm` @0x78f167. (`_nv031042rm`, `_nv029245rm`,
`_nv016162rm` — no 32S reloc found yet.)

**Classification `[A]`: these are interrupt-routing/setup routines, not the
boot-time PMC-enable sequence.** The PMC_ENABLE writes inside `_nv018219rm`
must have their invocation context established (boot vs runtime) before any
port.

**GK107 resolution `[D]` (2026-12-08, rigorous — closes open item B1.7-1):**
chipinfo subobj words for GK107 are now concrete: `_nv002949rm` fills
`subobj+0x10` (w10) via `_nv003185rm(arch=0x0e, impl=0x07)` → **w10 = 0x11**
(family branch `w10>>5` = 0, chip bit `1<<0x11` = 0x20000), and `subobj+0x14`
(w14) via the family-enum map — the `_nv023531rm` boot-identity caller passes
family-enum literal 0 → **w14 = 14** (`1<<14` = 0x4000). Exhaustive inbound-jump
enumeration of the three install labels (`code_r0x01df9428`→`_nv018218rm`,
`code_r0x01e1b6e5`→`_nv018219rm`, `code_r0x01e09291`→`_nv018217rm`) shows every
entry is guard-checked by a `1<<(w14&0x1f)` bit test; the required-w14 sets are
`_nv018218rm`←{4..9}, `_nv018219rm`←{11,12}, `_nv018217rm`←{1,2,3,10,14}. The
*only* guard that fires for w14=14 is `_nv018217rm`'s `& 0x4000` test, but it
lives in `code_r0x01dfc373`, which GK107 cannot reach: the fall-through gate
recomputes `1<<(w10&0x1f) & 0x80000` inline (bit 19; GK107 is bit 17 → 0) and
the sole inbound jump needs `uVar7 & 0x2000000` (bit 25 — no GK107 `uVar7`
value can hold it, whatever its liveness). The decompiler's `uVar7`
re-assignment reuse therefore does not affect the result. **Conclusion: with
the boot-identity chip word, GK107 installs NO slot-0x13d8 handler** — the
slot-0x13d8 interrupt-setup path is a boot no-op on this chip. Caveat: w14 is
re-settable at runtime by the RM-control handler `_nv023174rm` (which maps a
control arg through `_nv003186rm` into `subobj+0x14` and re-runs `_nv003093rm`);
that is a runtime reconfiguration path, not boot. When `_nv003093rm` is first
invoked (boot vs runtime) remains open (B1.7-2).

### B1.4 `_nv018440rm` = interrupt-setup dispatcher

`[D]` 0x290200, 1,312 B. Iterates `param_2+0x1a18` interrupt objects,
touches interrupt state at `param_2+0x1ee8/0x1ef0/0x1ef8/0x1f08`; installed
at slot 0x1870 by `_nv003093rm`.

### B1.5 False positives — `0x200` is not PMC_ENABLE in these

`[A]`/`[D]`:

- `_nv011468rm` (15 × immediate `0x200` in 637 B): a **512-byte buffer-fill
  self-test** (patterns 0xcd/0xab, progressive sizes 4→512, 7 iterations).
  The whole `_nv0114xx` family (vtable ctor `_nv038234rm`; `_nv011468rm` at
  slot 0xd0) is **NVSwitch code** — its calls relocate to `nvswitch_os_*`
  imports (33 of them, all undefined `U` in the ELF). Dead on a GK107
  MacBook; excluded from B1.
- `_nv009497/9503rm` (1 × `0x200` each): `func_0x0206d600(p, 0xc, 0x200,
  &out4, &out2)` — the `0x200` is an **RM-control argument**, not a BAR0
  offset; both are bit queries (`(v>>5)&1`, `(v>>0x14)&1`). Installer
  `_nv018935rm` fills a 10-entry global op table at `.data:0x15ad2a0–0x15ad300`
  with the `_nv00949x/00950x` family (the `movq $0x0` disasm lines carry the
  `R_X86_64_32S` relocations). `_nv021582rm` is a **.bss global** (0x14ac228),
  not a function — deref chain `[[global]+0x80]+0xa0`, then the slot-0x1d8
  call.
- Earlier false positives: `_nv011947rm`, `_nv023531rm`, `_nv030314/315rm`,
  `_nv033318rm` (0x200/0x140 hits).
- `_nv003300rm` = NVSwitch GPU-object ctor (`_nv035313rm(0x10cd8)` +
  `_nv002870rm`/`_nv002084rm` tree); `_nv033229rm` = another vtable
  installer (installs `_nv033113rm` at 0x1d8). `_nv033113rm` is a thin
  wrapper over `_nv014451rm` with status-0x10005 handling — not PMC.

### B1.6 Chip table and chipinfo construction

`[D]` Chip table at **file offset 0xadd920**, 113 × 12 B, entries
`{arch u32, impl u32, pad}`: [15]={0x0e,0x04}, [16]={0x0e,0x06},
**[17]={0x0e,0x07} = GK107**; [19]+ = Maxwell (arch 0x0f).

Identity→chipid packing in `_nv023531rm`:

```c
uVar5  = id >> 8 & 0xff;          /* id = identity reg value */
uVar16 = id >> 4 & 0xf;
if (uVar5 == 0x23 && (uVar16 == 10 || uVar16 == 0)) uVar16 = 4;
chipid = uVar16 | uVar5 << 4;
_nV003591rm(out, p, 0, p4, p5, chipid, family, 0, p9);
```

`_nv003591rm` = chipinfo object ctor: `_nv035313rm(0x2de0)` alloc, vtable
`_nv001837rm`, field fill via `_nv002882rm(obj, p4, p5, chipid, family, 0)`,
finalize `_nv002095rm(obj, p9)`. Siblings: `_nv003590rm` (0x1df0 obj, vtable
`_nv001836rm`), `_nv003592rm` (0x960 obj, vtable `_nv001838rm`).

`_nv002882rm` (1,522-line decompile) is the **chipinfo → per-engine HAL
vtable builder**: it reads the packed word `w = subobj(+0x60)->0x10`
(the subobj is at `chipinfo+0x60`, also reachable via `chipinfo->0x90`),
branches on family `w>>5` (0 or 1), and installs one handler per engine
slot 0x868–0xa40 keyed on `1<<(w&0x1f)` (e.g. slots 0x878/0x880/0x888/
0x890/0x898/0x8a0/… → `_nv022898/99rm`, `_nv022911…27rm`,
`_nv022995…023213rm`, …). `_nv002095rm` is the finalize chain
(`_nv002140rm(+8)`, `_nv002159rm(+0x60)`, `_nv002134rm(+0x78)`,
`_nv003014rm`, `_nv022825rm`, with matching teardown on error). The
subobj fill — where the +0x10/+0x14 words get their values — happens in
`_nv002949rm` (**decompiled 2026-12-08**): it writes `subobj+0x8 = self`,
`subobj+0x10 = _nv003185rm(arch, impl)` (the (arch,impl)→family-word table:
Kepler arch 0x0e → impl 4/6/7 = **0x0f/0x10/0x11**; Maxwell 0x0f → 0x13/0x14/0x15;
Pascal 0x10 → 0x16/0x17; …), `subobj+0x12 = _nv003188rm(arg∈{1,2,3})`, and
`subobj+0x14` = family-enum map {0x2010000→1 … 0x2090000→9, 0x3000000→10,
0x4000000→11, 0x4010000→12, **0→14**}. GK107 therefore gets **w10=0x11, w14=14**
via the `_nv023531rm` boot-identity caller (family-enum 0) — see the B1.3
resolution for the slot-0x13d8 consequence.

### B1.7 Open items for B1

1. ~~GK107's packed chip word → slot-0x13d8 handler choice~~ **RESOLVED
   2026-12-08**: w10=0x11, w14=14 → **no handler installed** (B1.3 resolution).
2. When slot 0x13d8 is invoked (boot-time vs runtime) — trace the users
   `_nv018440rm`/`_nv024632/33rm`/`_nv031042/054rm`/`_nv015170/16162rm`; also
   establish when `_nv003093rm` first runs (its only callers are the thin
   `_nv002870rm` wrapper @0x80bb71 and the RM-control `_nv023174rm` @0x43f82f).
3. The concrete BAR0 write primitive behind the `[obj+0x36d0]`→vtable
   slot 0x10 dispatch.
4. ~~Where 470 does its boot-time PMC init if not in the dead cluster~~
   **Partially resolved 2026-12-08 (B1.9):** `_nv000712rm` is memory-region
   setup, NOT PMC init; `_nv000734rm` is a trivial stub. The boot chain is
   `rm_init_adapter`→`_nv000712rm`→`_nv000711rm`→`_nv011947rm`, and
   `_nv011947rm` is a **read-only** PMC *discovery* orchestrator (pure vtable
   dispatch, no direct BAR0 writes). The real PMC writes sit in the
   chip-specific RM-control handlers → **open: which HAL row serves GK107 and
   which class-0xc handlers it installs** (B1.9 + item 6).
5. Unresolved reads: ~~the offset-4 register read in `_nv023531rm`~~ (resolved:
   a variant/capability check on bits 17:16, fallback `0x8f020` bits 13:12;
   affects only error-code selection, not chip identity), `0x8f020` itself, and
   ~~which register the `_nv030314/315rm` strap thunk reads via
   `[obj->0x1b8]->0x1000`~~ (resolved 2026-12-08, B1.9: `_nv002850rm` sets
   `obj->0x1b8 = obj`, so it is a same-object field, not a BAR0 read).
6. **GK107's HAL dispatch row** (new 2026-12-08): the 0x143xxxx region is a
   record table reached via accessor stubs; `_nv003439rm` is a record walker,
   not a handler-installing ctor, and the per-chip ctor lineage is corrected
   (`_nv003273rm`→`_nv003545rm`, not `_nv003073rm`). Identify the row serving
   GK107 and the PMC (class-0xc) handlers it installs — this is the concrete
   BAR0 write path B1 still needs. See B1.9.

### B1.8 Toolchain notes (post-MCP-removal)

- The ghidra/ida MCP namespaces are gone. Local pyghidra fallback:
  `GHIDRA_INSTALL_DIR=/workspace/.rea/ghidra-root/usr/share/ghidra`,
  `JAVA_HOME=/workspace/.rea/jdk25/usr/lib/jvm/java-25-openjdk-amd64`,
  run with `.rea/venv/bin/python /workspace/.rea/batch_decomp.py <names…>`.
  Shared Ghidra project stays read-only. JPype "Java slot is null" log noise
  is harmless; exit 0 = success. Ghidra `.text` base = objdump vaddr +
  `0x016110e0`.
- A server restart wiped `/tmp/opencode` once (all decompile artifacts lost,
  findings re-derived from the cached objdump). Decompile output is now
  **durable**: `batch_decomp.py` writes to `/workspace/.rea/decomp/<name>.c`.
- ELF layout: `.text` vaddr = fileoff − 0x40; `.data` vaddr = fileoff − 0x40
  (section vaddr 0xa5b020, off 0xa5b060); `.rodata` vaddr = fileoff −
  0xac7180. Earlier raw 8-byte "seed" hits were inside `.symtab` value
  fields — false positives. `nm` shows `__x86_indirect_thunk_*` and
  `nvswitch_os_*` as undefined imports (`U`).
- **Symbol addresses == objdump vaddrs (confirmed 2026-12-08):**
  `_nv011947rm`=0x50490, `_nv003183rm`=0x8bd3a0, `_nv003273rm`=0x88b260,
  `_nv003312rm`=0x89db50, `_nv003439rm`=0x8bf6c0, `_nv003073rm`=0x884390 all
  match `readelf -sW` st_value exactly. Section symbols `.text`/`.data`/
  `.rodata` have **st_value = 0** in `.symtab`, so a `.rodata + addend`
  relocation target is the addend (the section-header `.rodata` vaddr 0x20 is
  *not* the symbol value — do not add it twice).
- **dis470.txt is unreliable in two ranges:** a coverage gap
  0xa5ad00..~0xa5c800 (no instruction lines, headers missing — the
  `func_0x0206dXXX` "cluster" lives here and is actually `.data`) and a
  misaligned sweep 0x29ab0..0x29bd47. Cached instruction lines in the
  `_nv011947rm` region do not match relocation offsets. Regenerate fresh
  `objdump -d --start/stop-address` from the binary for those ranges; header
  gaps ≠ true function sizes.
- mawk lacks `strtonum` — use python for hex math on dis470/rel470.

### B1.9 Boot chain, PMC discovery orchestration, HAL table (2026-12-08 session) `[D]`

**Boot chain.** `rm_init_adapter` @0x99b7c0 → `_nv000712rm` @0x9a1a10 (call
@0x99b881) → `_nv000711rm` @0x99f8f0 (call @0x9a2923) → `_nv011947rm` @0x50490
(call @0x99f995). objdump vaddrs; Ghidra = +0x016110e0.

**`_nv000712rm` refutes the PMC-init hypothesis.** Its 55 KB decompile is the
RM-adapter **memory-region setup** (BAR/aperture bookkeeping), not PMC init.
`_nv000734rm` is a trivial stub (`func_0x0206d310(); return 1`) selected by
bit 3 of `pParams->0x11`. Closes the "likely PMC location" hint (B1.7-4).

**`_nv000711rm` = do-once resource enabler.** Checks `param_2->0xcb`, reads
flags via `func_0x0206d358`; if bit 0 set, iterates a 9×12 B table (Ghidra
0xbc59c0..0xbc5a2c ≈ objdump 0xa548e0) calling `func_0x0206d2c8(1,a,b,0,0,&out,
0,0)` per entry, sets `param_2->0xcb=1`; then calls `_nv011947rm(param_3)`; if
flags bit 2, sets `param_1->0x1f8 = _nv033318rm` (completion callback).

**`_nv011947rm` = boot-time PMC *discovery* orchestrator — read-only.** Builds a
state machine in `param_1` entirely via vtable dispatch, **no direct BAR0
writes**: (1) enumerate 11 intr-control, state array `param_1+0x26a0[]` stride
28 B, ret 0x1f retry path; (2) probe PMC offsets 0x200..0x208 via `_nv036038rm`
(control class 0xc) → mask at `param_1+0x285c` (bit `offset&0x1f`); (3)
per-engine {3,1,2,6,10} read of offset 0x205 (precheck `_nv039410rm`), state
`param_1+0x26b4[]` stride 0x1c (state +0, value +4), engines with bits
0x200/0x400/4/0x1000 recorded at +0x27d4/+0x27d8/+0x27dc/+0x27e0 (0xb = none);
(4) notify `*(*(lVar1+0x1d0))` with two found-booleans; (5) engine-3 param-1
read → `param_1+0x27f0`, dispatch on value bits 8:7 via `*(global+0x68)` vtable
ops (4,0)/(4,1)/(3,0)/(3,1)/(3,3); (6) probe class-0xc offsets 0x201 then 0x200
→ `param_1+0x2810` state (2 = available, 1 = not). Dispatch families:
`*(param_1+0x1ee8)`+0x1d8 (control object), `*(param_1+0x4f0)`,
`*(param_1+0x80/0x88/0x90)`, `*(_nv021582rm_global+0x268)`+0x80/0x88/0x90.
**The concrete BAR0 PMC writes live inside the chip-specific RM-control
handlers those slots point at** — i.e. in whichever HAL row serves GK107 (open,
B1.7-6).

**`func_0x0206d600` is a Ghidra artifact — resolved.** The decompiler names the
indirect call targets `func_0x0206dXXX` (cluster 0x0206d010..0x0206d850 =
objdump 0xa5bf30..0xa5c770). Relocations at the call sites in `_nv038998rm`
(0x4665dd/0x466612) and `_nv011947rm` (0x504b6e/0x505d08/0x507b6d/0x508ed2) are
all `R_X86_64_PC32 → __x86_indirect_thunk_rax/r9` — the "calls" are
`call *%rax` retpoline dispatches with rax loaded from a vtable slot
(`*(obj+0x1a8)`, `*(obj+0x10e0)`, …). Note 0xa5c520 ("func_0x0206d600") lies in
`.data` (`.text` ends 0xa5b016/0xa5b020), confirming a data-target naming
artifact. `func_0x0206d358` (flags getter), `func_0x0206d2c8` (resource enable),
`func_0x0206d6a0` (trace) are likewise dispatch/helper artifacts.

**HAL dispatch table @0x143xxxx — structure + correction.** 0x1430000..0x143fff8
holds 4279 `R_X86_64_64` entries. Row pattern: `{_nv003736rm, HAL-ctor FUNC,
.rodata ptr, 16-byte OBJECT chip descriptor, …rodata fn blocks…}`. `_nv003736rm`
(0x142745c) is a **shared 4-byte OBJECT** (value 0x6f697472), not a function;
the 16-byte OBJECTs (`_nv002578rm`@0x14327b0, `_nv002618rm`@0x1433010,
`_nv002759rm`@0x1436540) read all-zero on disk. Corrected thunk lineage
(relocation-filled `jmp` targets): `_nv003273rm`→`_nv003545rm` (0x88b100) —
**not** `_nv003073rm` as previously noted; `_nv003312rm`→`_nv003584rm`
(0x89d9d0)→`_nv003105rm`→`_nv020888rm`; `_nv003439rm`→`_nv003711rm` (0x8bf5e0).
**`_nv003439rm` is a record walker** (reads a size dword, `cmp $0x2f`,
array-indexes `(%r9,%rcx)`), not a handler-installing ctor — so 0x143xxxx is a
**record table** and the per-chip "HAL ctor" reading needs revision. The only
code refs into the region are three trivial accessor stubs (`_nv020419rm`/
`_nv020689rm` = `mov $0x1433008,%rax; ret`; `_nv027416rm` → 0x143fc28), i.e. the
table is reached via accessors, not a simple indexed dispatcher. **GK107's row
is not yet identified** (B1.7-6).

**Constructors / self-pointers.** `_nv002850rm` @0x88b0a0 sets `obj->0x1b8 = obj`
(+ subobjs 0x1a0/0x1a8/0x1b0) then tail-calls `_nv003073rm`; `_nv002968rm`
@0x8bf550 sets `obj->0x3c0 = obj` then tail-calls `_nv003183rm`. Resolves part
of B1.7-5: the strap thunk's `[obj->0x1b8]->0x1000` read is a same-object field,
not a BAR0 read.

**Assert tags.** `0x3921000`/`0x3e31000` are `_nv032177rm` assert-location tags
(with hash 0xe4a47bb), not register values; other tags seen: 0xeadace5/0x6090000,
0xe3b5d95/0x7c10000, 0xe3b5d95/0x7c50000.

## Open items (require deeper REA before silicon claims)

Tracked as Phase A/B steps of [`PORT-PLAN.md`](PORT-PLAN.md):

- ACR support on GK107 (`AcrFalconTarget`), FECS/GPCCS signed firmware bundles (B4).
- Kepler devinit / PMU boot sequences (B5).
- Exact NVDEC/NVENC class IDs and copy-engine count for GK107 (B7/E).
- Time/`NV_PTIMER` BAR0 offsets for Kepler usermode doorbells (live `0x9400`
  reads a running timer, so `NV_PTIMER` is at the Maxwell offset).
- ~~The GK107 generic FB physical-memory-size query~~ — **resolved**: Phase A1
  proved 470 has no live register/table sizing path for GK107 (negative
  result), and probe #2 measured the hardware path (see "Live probe #2"):
  per-FBPA `CSTATUS` sum at `((0x110+i)<<12)+0x20c` over `PTOP 0x2243c`
  partitions, `[16:0]` MiB — 2 × 0x400 MiB = the card's physical 2 GiB. The
  stride, the enable source (PTOP count; the `0x21c00` fuse block is absent on
  GK107) and the `0x11120c` FBPA1 dump are all confirmed on silicon.
- Correct GK107 `SEC2` Falcon base (`0x87100` is unimplemented; B3).
