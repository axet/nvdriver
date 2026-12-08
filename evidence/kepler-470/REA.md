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
