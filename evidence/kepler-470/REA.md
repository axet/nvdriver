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
`_nv003066rm` (`0x7a1050`) installs the EVO numbering `_nv028822rm` at vtable
slot `+0x1a8` when `family_word & 0xfe != 0` (GK107 `w10 = 0x11` qualifies), and
the NVDisplay numbering `_nv028823rm` only for the `dh & 3`/`dh & 0x1c`
(NVDisplay) branches. Kepler therefore uses the EVO path, not `v03_00`.

### EVO channel numbering — `_nv028822rm` (`0x1f31f0`)

The 6-entry jump table at `.rodata + 0x134cdc8` (file `0x1e13f48`) indexes on the
`_nv028833rm` channel kind and returns `channel = instance + delta`:

| kind | class(es) | delta |
|---|---|---|
| 0 CursorImm | `0x917a`, `0xc37a`, `0xc57a`, `0xc67a` | `+0x11` |
| 1 OverlayImm | `0x917b` | `+0x0d` |
| 2 Base/Window | `0x917c`, `0x927c` | `+1` |
| 3 Core | `0x917d`, `*7d` | `0` |
| 4 Overlay | `0x917e` | `+5` |
| 5 WindowImm | `0x9878`, `0xc378`, `0xc678` | `+9` |

This is **not** the 580 `_nv040092rm` Maxwell1 numbering (which puts OverlayImm
at `+9` / CursorImm at `+0xd`); it matches the Rust `evo_v0205_channel_num`
(`OverlayImm +0x0d`, `CursorImm +0x11`). Every arm rejects `instance > 3` with
`NV_ERR_INVALID_ARGUMENT = 0x1f`. The EVO user-area getters confirm the same
layout: `_nv028825rm` = `0x640000/0x1000` (core), `_nv028831rm` = `0x690000/0x1000`
(SFUSER), and `_nv028827rm`/`_nv028828rm` = `(channel + 0x640) << 12` bounded at
`0x10` (16) / `0x14` (20) respectively.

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

3. **The CSTATUS-summing family is not the GK107 sizing path.** `_nv029763rm`
   (reads `0x100800` enable/flags `&0xf`/`&0x10`, iterates enabled FBPA bits,
   reads CSTATUS via an offset callback `(p+0x1f18)->0x1b8` at `0x20c`, masks
   `0x1ffff` MiB, sums, writes `param_2+0x588` bytes / `+0x590` MiB, per-FB
   layout `+0x5b8..0x630`) and its caller/callee tree — `_nv003072/74/75/76/79rm`,
   `_nv003116rm`, `_nv003143rm`, `_nv029470/425rm`, `_nv030952rm`,
   `_nv022908/9rm`, `_nv025365rm`, `_nv023896rm`, `_nv024939rm`,
   `_nv025363/64rm` — are not the sizing path, but **not** because they are
   dead. An earlier revision called them "dead code" with "0 in-edges" and
   called the `_nv003074-077rm` "calls" at the top of `_nv003073rm` Ghidra
   mislabels; both claims were artifacts of the pre-correction reference model
   (which missed 32S immediate-field stores and section-relative calls). The
   corrected [`gists/nv470_refgraph.py`](../../gists/nv470_refgraph.py) shows
   the family is *referenced* and internally interconnected — `_nv003073rm`
   calls `_nv003074-077rm` through real PC32 relocs (0x88439a/0x8843a9…),
   `_nv003072rm`→`_nv029763rm` and `_nv003116rm`→`_nv022908rm` are real 32S
   stores, `_nv003115rm`→`_nv003116rm` a real PC32 call — i.e. *referenced*
   is not the same as *executed on GK107* (the chip guards inside the ctor
   chain decide that, and were not re-derived here). The sizing conclusion
   stands on independent evidence: the raw-immediate scan finds **zero**
   references to `0x11020c`/`0x11120c` in 470's `.text` (PORT-PLAN, "No
   CSTATUS reads exist at all"), Phase A1 found no live sizing path for GK107,
   and probe #2 measured the hardware path our driver actually uses (per-FBPA
   CSTATUS sum). Do not port this family as the sizing path.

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
   class `0x0e` with impl `0x04/0x06/0x07` (GK104/GK106/GK107). No size field.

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

## Live probe #4 — B1 PMC/INTR_ENABLE verify-only baseline (2026-12-08) `[O]`

Fourth read-only probe (module sha256 `ac71087d…`, container build,
`hardware_inventory=1`), same detached procedure and safety net as probes
#1–#3 (script: [`gists/kepler_live_probe4.sh`](../../gists/kepler_live_probe4.sh);
full log: [`live-probe-4.log`](live-probe-4.log)). Purpose: record the state
`devinit`/VBIOS leaves in the PMC block before any `nvidia_rs` write path
exists, now that B1.10/B1.11 classify B1 as verify-only, and add the
interrupt-enable pair to the inventory.

Result — first open still refused with errno 95 (by design), and:

```
inventory 000140 00000000   ← PMC_INTR_EN_0: zero
inventory 000144 00000000   ← PMC_INTR_EN_1: zero
inventory 000200 fc37b1ff   ← PMC_ENABLE: unchanged from probe #3
inventory 000000 0e7290a2   ← PMC_BOOT_0 unchanged
bringup note 4c470009 80000000 / 4c47000a 00000000   ← 2 GiB again
```

Two facts follow. (1) `PMC_ENABLE` is identical to probe #3 before and after
our BAR0 touches, confirming the read-only inventory changes nothing it does
not own. (2) The interrupt-enable pair is **zero on a freshly-bound card**:
`devinit` does not arm PMC interrupts, so the stock driver must program them
later (channel/IRQ bring-up), not during adapter init. That keeps B1
verify-only and moves the INTR_ENABLE *writer* question to B7, where the
per-channel HAL will be ported. Cleanup clean (final driver nouveau, taint
12801, no D-state tasks).

## Live probe #5 — post-rebase regression of the B1 baseline (2026-12-08) `[O]`

The branch was rebased onto `origin/master` (182 upstream commits, base
`cf955f97` → `793ed464`, then the 14 Kepler commits). Because that rebase
touched `adapter_start.rs`, `legacy_hal.rs`, `vram.rs`, `hardware.rs` and the
kernel shims, the identical read-only probe was repeated with the rebased
module (sha256 `f9fc229d…`; script:
[`gists/kepler_live_probe5.sh`](../../gists/kepler_live_probe5.sh); full log:
[`live-probe-5.log`](live-probe-5.log)).

Result is bit-identical to probe #4 on the same card:

```
inventory 000000 0e7290a2
inventory 000140 00000000   ← INTR_EN_0 still zero
inventory 000144 00000000   ← INTR_EN_1 still zero
inventory 000200 fc37b1ff   ← PMC_ENABLE unchanged
bringup note 4c470009 80000000 / 4c47000a 00000000   ← 2 GiB
open errno=95 (ENOTSUP)
```

Cleanup clean (nouveau rebound, taint 12801 baseline, no D-state tasks), so
the rebase did not change the Kepler admission, refusal, inventory or sizing
behaviour on silicon.

## Phase B1 — PMC/intr-init REA (in progress, 2026-12-08) `[A]`/`[D]`

Static analysis of the 470.256.02 boot path per `PORT-PLAN.md` B1. Evidence
tags per repo convention: `[A]` static analysis, `[D]` decompiled code,
`[O]` observed on original hardware (none in this section yet).

### B1.1 Liveness — the dedicated PMC/INTR HAL cluster is referenced; GK107 never executes its writes

`[A]` An earlier revision called the `_nv003108rm`/`_nv003109rm` PMC/INTR
HAL-constructor cluster "DEAD in 470 — zero incoming edges, not data-seeded".
That verdict was an artifact of the pre-correction reference model: the
corrected [`gists/nv470_refgraph.py`](../../gists/nv470_refgraph.py) finds
one real PC32 in-edge each, from `_nv002877rm` (0x8a6ff5/0x8a7001), itself
reached from `_nv003585rm` ← `_nv021375rm`/`_nv003313rm` — so the cluster is
*referenced*, not dead. Whether it *executes* on GK107 is a chip-guard
question that was not re-derived here; the settled result is the silicon one
(B1.2+): 470/GK107 never writes `PMC_ENABLE` (0x200) or `INTR_ENABLE`
(0x140/0x144). The 19 B1 candidate functions in `.rea/tmp/b1_liveness.txt`
(model: [`gists/kepler_liveness.py`](../../gists/kepler_liveness.py),
name-keyed; FUNC relocs matched by symbol name, addend only when the symbol
is empty) stand as the candidate set; its "unreachable" verdicts for
individually-referenced functions mean "not executed on the emulated GK107
path", not "no references".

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
`{arch u32, impl u32, pad}`. Rows 13–52 re-dumped exactly on 2026-12-09:

| rows | arch/impl | family |
|---|---|---|
| 15–17 | `0x0e`/`4,6,7` | Kepler GK104/GK106/**GK107** |
| 18 | empty | — |
| 19–21 | `0x0f`/`0,1,2` | GK110-class |
| 22–23 | `0x10`/`8,6` | GK110-class |
| 24–25 | `0x11`/`7,8` | Maxwell1 |
| 26–28 | `0x12`/`0,4,6` | Maxwell2 |
| 32–37 | `0x13`/`0,2,4,6,7,8` | Pascal |
| 42 | `0x14`/`0` | Volta |
| 45–49 | `0x16`/`2,4,6,8,7` | Turing |

`_nv003185rm` maps `(arch,impl)` to a **family word that equals the chip-table
row index** (verified at every sampled pair): `(0x0e,4/6/7)→0x0f/0x10/0x11`,
`(0x0f,0/1/2)→0x13/0x14/0x15`, `(0x10,8/6)→0x16/0x17`, `(0x11,7/8)→0x18/0x19`,
`(0x12,0/4/6)→0x1a/0x1b/0x1c`, `(0x13,0/2/4/6/7/8)→0x20–0x25`,
`(0x14,0)→0x2a`, `(0x16,2/4/6/8)→0x2d–0x30`. GK107 `(0x0e,7)` → row 17 →
`w10 = 0x11`. The 580 `CHIPS` table (`generated.rs:2524`) zeroes rows 0–23 and
starts at row 24 `(0x11,7)`, i.e. it is compacted relative to 470 from row 29,
not a row-for-row copy.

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
3. ~~The concrete BAR0 write primitive behind the `[obj+0x36d0]`→vtable
   slot 0x10 dispatch~~ **Resolved 2026-12-08 (B1.10):** the write
   primitive is `_nv033148rm` (wr32 @0x998060) in the bounds-checked
   window-descriptor family `_nv033143..148rm`; `obj->0xa0` → fnptr
   `+0x298` → `_nv033221rm` stub. The remaining unknown is only the
   `[obj+0x36d0]`-specific strap fast path (see B1.10 open items).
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
   **Updated 2026-12-08 (B1.10):** this is largely answered at the
   *discovery* layer — the class-0xc machinery is `_nv036038rm` +
   `_nv009752rm` + `_nv039410rm`, and `_nv011947rm` drives it read-only.
   What remains is whether any GK107 path *writes* `0x200`/`0x140`/`0x144`.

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

### B1.10 PMC implementation-discovery machinery + MMIO primitives (2026-12-08 session, part 2) `[D]`

**`.rodata` file-offset convention — settled empirically.** `.rodata` has
`sh_addr = 0x20`, `sh_offset = 0xac71a0`, and its section symbol has
`st_value = 0`, so a `R_X86_64_32S` addend `A` resolves to file offset
`0xac71a0 + A` / vaddr `0x20 + A` (Ghidra address = `0x100000 + vaddr`).
Verified two ways: (a) the chip-identity table rows (class `0x0e`, impl
`4/6/7`) land at file `0xadd9d4`; (b) scanning `.rodata` for the unique
signature `dword[p]=0x200, [p+0x30]=0x201, [p+0x60]=0x202` finds exactly
one hit, section offset `0x1337860` → file `0x1dfea00`. Earlier apparent
"random bytes" came from adding only part of the base (`0x1bfe…` instead
of `0x1dfe…`). The 32-bit values in these tables are *data*, not reloc
addends; the only relocations in the region are three `R_X86_64_64`
sites at section offsets `0x1337800/08/10` (→ `.text` `0x502c0`/`0x501b0`).

**`_nv036038rm` @0x4fee0 (359 B) = translate-and-verify reader.** Full
derived pseudocode (every path disassembled):

```
status translate(adapter, int *class, uint32 *offset):
    if (!class)  assert(0x1b20000)             # _nv032177rm/0x7617b0 pair
    if (!offset) assert(0x1b30000)
    c = *class;  o = *offset
    if (c <= 0xa):
        if (o <= 0x1ff) return 0               # no-op, values untouched
        return _nv009752rm(c, o, offset) ? 0 : 0x56   # static canonical map
    if (o <= 0x1ff): assert(0x1ca0000); return 0x1f
    idx = o - 0x200
    if (adapter->impl_mask[+0x285c] >> idx) & 1:       # cached translation
        *class  = adapter->A[+0x2814+4*idx]
        *offset = adapter->B[+0x2838+4*idx]
        return 0
    for cand in [4,3,2,1,0,5,6,10,7,8,9]:               # rodata+0x1337824
        uint32 v
        if (_nv009752rm(cand, o, &v) != 0)      continue
        if (_nv039410rm(adapter, cand, v) != 0) continue
        *class = cand;  *offset = v;  return 0
    return 0x56
```

Two details that matter: the success path stores through the *caller's*
pointers (`mov %r12d,0x0(%r13)` / `mov %edx,(%r15)` @0x50028), and the
loop bound is a relocated `cmp $list_end,%rbx` (addend
`.rodata+0x133784c` @0x4ff91) — the first candidate `4` is implicit
(`mov $0x4,%r12d`), then the ten-entry list supplies `3,2,1,0,5,6,10,7,8,9`,
i.e. all eleven classes exactly once. Candidates are tried in that fixed
order; first `(class, sub-offset)` pair that both maps and validates wins.
Read registers: `%r14`=adapter, `%r13`=&class, `%r15`=&offset, `%rbx`=list
cursor, `%r12d`=candidate.

**`_nv009752rm` @0x4fd90 (171 B) = static canonical-offset table.** Guards
in order: `out != NULL` (else assert `0x1560000`), `class <= 0xa` (assert
`0x1590000`), `offset > 0x1ff` (assert `0x15c0000`); any failure → `0x1f`.
Scans **9 entries × 48 B** at `.rodata+0x1337860`, entry =
`{canonical_offset, class0…class10}` (12 dwords). On a canonical-offset
match it returns `entry[1+class]`: `0` → `0x56`, else `*out = value`,
return `0`; no match → `0x57`. Table contents, read from file `0x1dfea00`:

```
offset   c0  c1  c2  c3  c4  c5  c6  c7  c8  c9 c10
0x200     3   5   5   5   5   0   0   5   0   0   0
0x201     4   6   6   6   6   0   0   6   0   0   0
0x202     6  10   0  10  10   0  10   0   0   0  10
0x203     7  11   0  11  11   0  11   0   0   0  11
0x204     0  12  12  12   0   0   0   0   0   0   0
0x205     5  13  19  13   0   0  13   0   0   0  13
0x206     0  14   0  14   0   0   0   0   0   0   0
0x207     0  16  16  16   0   0   0   0   0   0   0
0x208     0   0   0  21   0   0   0   0   0   0   0
```

**`_nv039410rm` @0x50050 (286 B) = per-class availability validator.**
Entry requires `class <= 0xa || class == 0xc` (else assert `0xb00000` →
`0x1f`). Calls `_nv036038rm(adapter,&class,&offset)`; non-zero → `0x56`.
The *resolved* class must be `<= 0xa` (else assert `0xb70000` → `0x1f`).
Per-class state block is `adapter + 0x26a0 + class*28`; `state = block[0]`:

- `state == 2 || state == 4`: `maxbyte = block[0xc]`; if `(offset>>3) >
  maxbyte` → `0x56`; else test bit `offset&7` of byte
  `block[4 + (offset>>3)]` (i.e. the 8-byte bitmap at `0x26a4`). Bit set
  → `0`; clear → `0x56`.
- `state == 1` → `0x59` (present but unavailable).
- anything else → assert `0xdb1000`, return `0x57`.

Status codes: `0x56` = not supported / no implementing class, `0x57` =
invalid argument / table miss / unknown state, `0x59` = state-1
unavailable, `0x1f` = assert/fatal (assert idiom is the
`_nv032177rm(hash 0xe4a47bb, tag)` + `_nv031507rm()` pair).

**Who fills `+0x2814` / `+0x2838` — resolved: `_nv011947rm` itself, through
`_nv036038rm`'s caller pointers.** The probe loop at `0x50590..0x505fc`
is:

```
adapter->impl_mask[+0x285c] = 0
r12 = &adapter->A[0]                       # 0x2814
for (off = 0x200; off <= 0x208; off++):     # 9 iterations, stride 4
    r12[0]        = 0xc                     # pre-fill class = PMC (0xc)
    *(r12 + 0x24) = off                     # pre-fill offset (0x2838 + 4*i)
    rc = _nv036038rm(adapter, &r12[0], &r12[9])
    if (rc == 0 && r12[0] != 0xc)
        adapter->impl_mask |= 1 << (off - 0x200)
    r12 += 1                                # dwords
```

`0x2838 - 0x2814 = 0x24`, so the two arrays are 9 dwords each
(`A[0..8]` at `0x2814`, `B[0..8]` at `0x2838`), followed by the 32-bit mask
at `0x285c` — exactly one slot per canonical offset `0x200..0x208`. The
pre-fill is the failure detector: if no class implements the offset the
translator leaves `class = 0xc` and no mask bit is set. On success it
overwrites the same two words in place (0x50028), because the caller passed
the array elements themselves as in/out pointers. There is **no separate
cache-fill function**; the earlier "direct displacement store" search
failed because the stores are `mov %r12d,0x0(%r13)` / `mov %edx,(%r15)`,
not absolute `+0x2814` displacements. Cache hits (0x4ff4b) read the same
two arrays.

**MMIO primitive family — the real BAR0 access path.** Six bounds-checked
primitives: `_nv033143rm` rd8 @0x9980d0, `_nv033144rm` rd16 @0x998110,
`_nv033145rm` rd32 @0x998150, `_nv033146rm` wr8 @0x997fe0,
`_nv033147rm` wr16 @0x998020, `_nv033148rm` wr32 @0x998060. Signature
`(adapter, window, offset[, value])`; the window descriptor is
`{base@0, size@0x10}`, and an out-of-bounds access asserts via
`_nv032177rm` (tag `0xed2ad0a`). The rd32/wr32 variants first call
validate hooks `_nv040618rm`/`_nv040619rm`; a non-zero byte result
short-circuits and skips the access. Wrapper stubs `_nv033216rm` …
`_nv033221rm` (@`0x4c390..0x4c527`) load `obj->0xa0`, dispatch fnptr
`+0x298` through `__x86_indirect_thunk_*`, and tail-call the primitive;
the rd32 stub `_nv033218rm` has 41 call sites, the wr32 stub
`_nv033221rm` 18. Write bundles `_nv009823rm`/`_nv011262rm`/
`_nv016974rm`/`_nv009946rm` have zero reloc refs (fnptr-table reachable
only). **Port consequence:** the Rust MMIO helper should preserve the
window-descriptor bounds model instead of raw pointer arithmetic, and the
rd32/wr32 validate-hook short-circuit ordering.

**Strap-decoder family and slots `0x1000`/`0x1008` — GK107 is conditional,
not fixed.** `_nv030314rm` and `_nv030315rm` are byte-identical (101 B,
one-shot guarded by `obj+0x1458`): read a strap word from
`[obj->0x1b8]->0x1000` (same object, `_nv002850rm` sets `obj->0x1b8=obj`),
then `+0x145c = (w>>16)&0xff`, `+0x1460 = 0x200 << ((w>>24)&0xf)`,
`+0x146c = w & 0xffff`, `+0x1464 = w>>28`. `_nv030316rm` (143 B) adds
`+0x1468 = w & 0xffff` and, when that is zero, an assert plus
`+0x146c = 0x200<<n / (w&0xffff)`. `_nv030317rm` (199 B) is the richer
consumer variant. Providers: `_nv030809rm` (35 B) calls
`_nv035988rm(obj+0x2910, 0, 0, <desc>, 0)` → `_nv011261rm(dev,
&obj->0x20, …, 0x20, …)`, which resolves the BAR offset then selects
rd8/rd16/rd32 by width; `_nv030810rm`/`_nv030811rm`/`_nv030812rm` are
variants selected by w10 mask; `_nv030808rm` is `return 0`;
`_nv030318rm` is a nop.

Installer dispatch in `_nv003073rm`:

- `w12` is **runtime**, not a chip constant: `_nv003188rm(iVar6)` maps
  `1→0, 2→1, 3→2` and leaves the field untouched otherwise, and
  `_nv023531rm` computes `iVar6 ∈ {1,2,3}` from boot flags
  (`code_r0x0163ac70` and the `iVar6 = 1/2/3` assignments).
- `w12 == 0` → slot `0x1000 = _nv030808rm` (returns 0), slot
  `0x1008 = _nv030318rm` (nop).
- `w12 ∈ {1,2}` and w10 class 0/1 → `_nv030316rm`/`_nv030317rm` for
  w10 ∈ `0x43f`/`0x23ebe000`, and `_nv030809rm.._nv030812rm` for
  w10 ∈ `0xfb8000`/`0x1f000000`. The `_nv030314rm`/`_nv030315rm`
  installs at `code_r0x01e9b283` (`0x3fb8000`/`0x1c000000`) live only on
  this branch.
- GK107 (`w10 = 0x11`, `w10>>5 = 0`) therefore reaches the strap decoders
  only if `w12 != 0` at run time. **Do not treat `+0x145c…` strap fields as
  a fixed part of Kepler bring-up**; confirm `w12`/`+0x1458` on silicon
  before porting them.

**Identity and installer corrections (same session).** `_nv023531rm`
@0x29ab0 is the GPU attach/identity handler (called from `_nv000712rm`
@0x9a2485): it reads `PMC_BOOT_0` (0x0) and `PMC_BOOT_42` (0xa00) through
`_nv033145rm`, decodes chip/revision, then calls `_nv003591rm` →
`_nv002882rm` → `_nv002949rm` to fill `subobj+0x10` (w10, via
`_nv003185rm`), `+0x12` (w12) and `+0x14` (w14, family map `0→14`). It is
not a PMC writer. `_nv003073rm` @0x884390 is a per-chip handler-table
installer (writes device-object fnptr slots such as `+0xdb8`, `+0xdc0`,
`+0x1000`, `+0x1008`, `+0x1010`), also not a register writer.

**Consequences for the Kepler port.**

1. For GK107 the 470 "PMC init" is *discovery and read*: this cluster
   issues no BAR0 writes. `PMC_ENABLE` (0x200) and the INTR_ENABLE pair
   (0x140/0x144) must be treated as read/verify/preserve unless a live
   trace later proves a write. Probe #3 already saw `PMC_ENABLE =
   0xfc37b1ff` before our code touched BAR0, consistent with VBIOS/devinit
   having programmed it.
2. Reproducing the *observable* discovery results (implemented mask, per-
   class cache, availability state `+0x2810`) is safe and useful for
   diagnostics; inventing a different class mapping is not. The static
   table above is the canonical `(offset × class) → sub-offset` map.
3. The MMIO primitive family is the template for our BAR0 accessor
   (bounds-checked window descriptor, validate-hook short-circuit).

### B1.10 open items (supersede/extend B1.7)

- Confirm GK107's runtime `w12` (and whether `+0x1458` is ever set) on
  silicon before deciding on strap support.
- The `[obj+0x36d0]` → vtable-slot `0x10` fast path inside `_nv035988rm`
  (strap read) still needs its final target identified; the generic write
  primitive is `_nv033148rm` (via `_nv033221rm`).
- Still open: which live handler performs the *write* of `PMC_ENABLE` /
  `INTR_ENABLE` on GK107, if any (B1.7-4/B1.7-6).

### B1.11 PMC write hunt — no PMC write in the adapter-init path `[D]`/`[O]`

Question: does 470 write `PMC_ENABLE` (0x200) or `INTR_ENABLE` (0x140/0x144)
during GK107 adapter init? Evidence says **no**; probe #4 then showed the
interrupt pair is still zero on silicon, so arming belongs to a later phase.

- **Write-primitive census.** Exactly 18 `_nv033221rm` (wr32) call sites
  exist in the whole kernel object. Their offsets are engine/register
  windows (`0x88000+`, `0x88704`, `0x8a000+`, `0x1000c+`,
  `0x1610+…`, and register values loaded from tables), never `0x200`,
  `0x140`, `0x144`, and no site sits in `_nv011947rm`. A fixed PMC write in
  the adapter-init path would have shown up here.
  *Scope limit:* the four fnptr-table write bundles that call the
  `_nv033148rm` primitive directly (`_nv016974rm`, `_nv009823rm`,
  `_nv011262rm`, `_nv009946rm`; zero relocation references each) compute
  their offset as `struct-field base + argument`, i.e. they are generic
  RM-control accessors, not boot constants. They remain the place to look
  when B7 needs the INTR_ENABLE writer.
- **All `_nv036038rm` callers are query/config paths**, not hardware
  writers: `_nv011947rm` (discovery loop), `_nv021760rm` (translates
  canonical 0x202/0x203), `_nv014451rm` (implemented-bitmap get/set; may
  copy `+0x26a4` and set state 1, returns `0x10005`), and `_nv018824rm`
  @0x22f09e (queries the translation and then reads the cache words
  `+0x2814`/`+0x2838` directly at 0x22f0b0 — direct confirmation the cache
  is persistent state consumed outside `_nv011947rm`).
- **The only `0x200` reference in this cluster is a query**: at 0x50940
  `_nv011947rm` calls `_nv039410rm(adapter, 0xc, 0x200)`; success sets
  `+0x2810 = 2`, failure sets `1`. No value is written to BAR0.
- **GK107's PMC-ish HAL slots are stubs**: `_nv003073rm` installs
  `_nv030112rm` @0x883480 (`repz ret`, 2 B) into `+0xdb8`,
  `_nv030486rm` @0x8751d0 (`xor eax,eax; ret`, 3 B) into `+0xdc0`, and
  `_nv030527rm` @0x882ef0 (`repz ret`, 2 B) into `+0xdc8`. Compare
  `_nv030110rm` (168 B) and `_nv030111rm` (72 B), which are the real
  handlers for other chips.
- **Wrapper-stub map corrected/confirmed:** `_nv033219rm` @0x4c390 →
  `_nv033146rm` wr8, `_nv033220rm` @0x4c3d0 → `_nv033147rm` wr16,
  `_nv033221rm` @0x4c410 → `_nv033148rm` wr32, `_nv033216rm` @0x4c450 →
  `_nv033143rm` rd8, `_nv033217rm` @0x4c490 → `_nv033144rm` rd16,
  `_nv033218rm` @0x4c4d0 → `_nv033145rm` rd32.

**Port decision:** B1 for Kepler is a **verify-only** step. Read
`PMC_ENABLE` and the INTR_ENABLE pair, log them, and preserve them. Do
not emit a write sequence that 470 does not have. Probes #3/#4 both
recorded `PMC_ENABLE = 0xfc37b1ff` before our first BAR0 touch, consistent
with VBIOS/devinit having programmed it, and probe #4 recorded both
`INTR_EN_0/1 = 0`, so nothing in this phase may arm interrupts either.

## Phase B2 — PFB/FB init REA (2026-12-08) `[D]`

Question: which PFB/FB registers does 470 program for GK107 during adapter
init, and does the driver enable the FBPAs or publish VRAM geometry itself?

Answer: **the device/FB HAL writes nothing in the FBPA/MC aperture.** FBPA
training/enable, MC configuration and the memory-size register all come from
VBIOS devinit and are only read/consumed, never written, by the device/FB HAL.
B2 is therefore a second verify-only step, and the MMU plumbing that *does*
touch `0x100xxx` belongs to Phase C, not B2. The FBPA writes that do exist in
470 are a ClockManager timing replay and an FB-address-pair control path
(§B2.4b) — clock-domain and page/address programming, not memory init — so they
are excluded from the B2 write set rather than overlooked.

### B2.1 Method — emulate the device/FB HAL constructor, not the decompiler

`_nv002850rm` @0x88b0a0 (objdump vaddr) is the only relocation-named caller of
the device/FB HAL constructor; it initialises the object's self-pointers
(`+0x1b8`/`+0x1a0`/`+0x1a8`/`+0x1b0`) and **tail-jumps** to `_nv003073rm`
@0x884390 (`jmp` at 0x88b0ee, relocation field 0x88b0ef). `_nv003073rm` is
0x6d0c bytes and writes the function-pointer table at object offsets
`+0x78 … +0x1358`, calling four sub-constructors `_nv003074rm`…`_nv003077rm`
for the chip-sensitive rows.

Reading that 4203-line decompile by hand (and chasing `func_0x0206dXXX`
indirect-call artifacts) is error-prone, so the table was recovered by
**running the constructor in Unicorn** against the relocated 470 object:

```
gists/kepler_hal_slots.py 0x11 0 14        # GK107 (w10=0x11 w12=0 w14=14)
gists/kepler_hal_slots.py 0x11 1 14        # GK107, runtime w12=1
gists/kepler_hal_slots.py 0x11 2 14        # GK107, runtime w12=2
gists/kepler_hal_slots.py 0x14 0 14        # GM107 (w10=0x14)
gists/kepler_hal_slots.py 0x17 0 14        # GP107 (w10=0x17)
```

The harness is `tools/rmapi_binary_emulator.py` (already used for the 470/580
oracle work). Kernel externals are stubbed to 0; the constructor only reads the
three chipinfo words (`+0x10`/`+0x12`/`+0x14`) and writes the table, so no
fixture is needed. **The sub-constructors must not be stubbed** — the first
version that did so produced byte-identical tables for GK107 and GM107, which
was the tell that the chip-sensitive slots live inside them.

Dumps are checked in under `evidence/kepler-470/hal-slots-*.txt` (591 stores
each, 208 of them in the first 0x1000 bytes, `rc=0`). Cross-check against the
hand REA: slot `+0xdb8` = `_nv030112rm` @0x883480, exactly as B1.11 found
independently. Variant differences: w0→w1 20 slots, w0→w2 60, GK107→GM107 24,
GK107→GP107 22.

### B2.2 What the table already settles

- `_nv030970rm` (slot 0x07f0) reads `0x100770`/`0x100778` and writes
  `0x100750`/`0x100770`/`0x100778`; `0x11c100` in it is a **chip-class
  bitmap** (`bt %rdx,%rcx`, i.e. `0x11c100 >> chipid & 1`), not an address.
  The same bitmap appears in `_nv029919rm`, `_nv030113rm`, `_nv030968rm`,
  `_nv029977rm`, `_nv030727rm`, `_nv030952rm` — six of the eight "FBPA
  immediate" hits in a naive scan were this constant.
- `_nv030610rm` (slot 0x1268) installs register **access windows** for the
  ranges `0x13ca00..0x13caff` and `0x13c900..0x13c97f` via `_nv035979rm`
  (fifth/sixth arguments are range bounds, not writes).
- The GK107 table differs from GM107 at exactly the chip-gated rows
  (`0x0358`, `0x0380`, `0x0390`, `0x0398`, `0x03b8`, `0x03c0`, …), and from
  GM107 only at `0x1268` (`_nv030610rm` vs `_nv030609rm`) within the first
  0x1000 bytes — the FB/device HAL split is real and chip-parameterised.

### B2.3 PFB-aperture write census (constant offsets)

Two independent passes, both reproducible with
`gists/kepler_hal_pfb_census.py <slot-dump>`:

1. **Direct masked-write funnel** (`_nv035993rm` / `_nv035994rm` /
   `_nv033221rm`, SysV argument 4 = BAR0 offset in `%ecx`), resolved by
   walking back from each funnel call site to the nearest write of `%ecx`.
   Only **six** installed GK107 slots write a constant PFB register:

   | slot | function | constant PFB registers |
   |---|---|---|
   | 0x0548 | `_nv030788rm` | `0x100c34` |
   | 0x0730 | `_nv030298rm` | `0x100760`, `0x100764`, `0x100768` |
   | 0x0a40 | `_nv030723rm` | `0x100d74` |
   | 0x0b60 | `_nv031087rm` | `0x100cac`, `0x100cb0` (reads `0x100c80`) |
   | 0x0c60 | `_nv030964rm` | `0x100800` |
   | 0x0d88 | `_nv030584rm` | `0x100c10` |

   None is in the FBPA/MC aperture. Their meaning is the MMU/L2 plumbing the
   repo already models for Maxwell:
   `0x100c10` = sysmem flush buffer (`kmemsysProgramSysmemFlushBuffer_GM107`,
   `acr_bringup.rs`/`bar1_bringup.rs`), `0x100cac`/`0x100cb0` = MMU atomic
   capability (`_nv031087rm` polls `0x100c80` bit 15 before setting
   `0x80000000`), `0x100800` is the field `_nv030506rm` reads as
   `>>28 & 7`, and `0x1007xx`/`0x100d74` are the L2/flush config words.
2. **Indirect write services** (not censused by the funnel relocation):
   - `_nv031129rm` (slot 0x0748) is a per-partition masked write whose
     register offset is *argument 4 from its (indirect) caller*; it has zero
     relocation-named callers, i.e. it is an RM-control service, not an init
     path.
   - `_nv030970rm` (slot 0x07f0) writes `0x100710`/`0x100750` via
     `__x86_indirect_thunk_rax` (the funnel target resolved at runtime), and
     only when `pParams->0x46a0 != 0` (runtime L2 config).
   - `_nv030769rm` (slot 0x1260) writes the VBIOS PROM window
     `0x700000 + offset`, not PFB.

### B2.4 The device/FB HAL never touches the FBPA/MC aperture

The funnel census only finds *constant* offsets. To close the
dynamically-computed case, take the transitive closure of direct
`R_X86_64_PC32/PLT32` calls from **all 591 installed slots** and intersect it
with every function in the object that materialises an immediate in
`[0x110000,0x120000)` (excluding the `0x11c100` bitmap):

```
slots: 591   functions: 38813
closure depth 7   functions 925   FBPA/MC hits 0
```

The 925-function closure is the entire reachable driver surface behind this
HAL table, and not one of them contains any FBPA (`0x110xxx`), PFB-config
(`0x118xxx`) or MC constant. The 108 functions in the object that do contain
such constants (`_nv009510rm`, `_nv009926rm`/`_nv009927rm`, `_nv019399rm`,
`_nv0344xxrm`, `_nv040181rm`, …) are reached from clock/perf, FB address-pair,
FIFO/LTC and RM-control paths (B2.4b), none of which is installed in this
table. `0x110000`/`0x118xxx` also never appear as a shifted base (`$0x110`,
`$0x118`) in this closure.

**Scope limit:** indirect dispatch (`call *%rax` retpoline) cannot be followed
statically; `_nv031129rm` above is exactly such a generic service. It is not a
boot-path object method: it is installed at slot 0x748 of the *ClockManager*
table (B2.4b), and the only writes that table performs at init time are clock
programming.

### B2.4b The FBPA writers that do exist: ClockManager timing, and an address pair

A second pass over the whole object (not just this HAL table) finds two groups
of installed HAL methods that write the FBPA aperture. Neither is memory init.

**ClockManager timing replay.** `_nv015283rm` (objdump 0x17a7b0) is a
table-replay service. It builds
`offset = 0x110000 | (index & 0x3fff) | desc->+0x10` and writes
`desc->+0x8` there through `_nv035994rm`, after asserting
`index <= desc->+0xc`. The `0x110000 | …` form is why a plain `$0x110000`
immediate scan misses it; B2.1's funnel census resolves it because the offset
is an argument to the masked-write primitive.

It is installed at slot **0x848** of a **105-slot** table built by
`_nv003049rm` (slots 0x728..0xa68), not by the device/FB constructor:

```
_nv003468rm                (alloc 0x2340, objSetImpl _nv001709rm default = stub)
  → _nv002788rm            (construct, interface _nv002498rm)
    → _nv003047rm          (chip-gated HAL install)
      → _nv003049rm        (105 slots; +0x848 = _nv015283rm)
```

`_nv001709rm` (`.rodata` sec-offset 0x142d120 → vaddr 0x142d140) begins with
`{0x2340, 0xbcadd3}`, and **`0xbcadd3` is the ClockManager class magic** —
`analysis/closed-driver-580/first-open-spine.md` §2.3 row `+0x2058 … 0xbcadd3
ClockManager`, and the 580 setter `_nv030241rm` stores `0xbcadd3` at the
ClockManager field. The descriptor's `+0x10` function is `_nv003196rm`, a
5-byte `mov $0x56,%eax; ret` stub, i.e. it is the *default* implementation
table; the real constructor is `_nv003468rm` @0x797e40 (338 bytes, first
instruction `mov $0x2340,%edi`) and `gists/kepler_clockmanager_class.py`
re-derives all of this from the object. The 105 slots agree independently: 32
of them carry register immediates and they are dominated by PLLs (62 hits in
`0x137xxx`, 20 in `0x132xxx`, e.g. `_nv015700rm` writes `0x137300`/`0x137310`/
`0x1373ec..0x1373f8` and `0x132040`). This is clock/PLL programming; the FBPA
write is a clock-domain FBPA timing update, not FBPA enable or training.

Consequence for the port: FBPA **enable/training** still has no 470 write path
(§B2.5), but FBPA **timing** registers are written by the clock domain. Those
belong to the clock/perf phase (where the repo already programs PLLs on
Maxwell), not to B2, and they must be ported with the ClockManager HAL and its
VBIOS clock tables — never replayed blind from a guessed table.

**The FBPA address-pair control path.** `_nv009926rm` / `_nv009927rm` write the
64-bit FBPA pair `0x110040` (low) / `0x110044` (high) with an address produced
by `_nv029580rm(param_2, 1, 0)` plus a caller-supplied offset, and
`_nv009928rm` writes the pair `0x1103c0`/`0x1103c4`. They are installed by
`_nv003122rm` (immediate function-pointer stores, `R_X86_64_32S`) and called
only from `_nv025722rm`/`_nv025747rm`/`_nv025723rm`/`_nv025748rm`, which walk a
per-entry table at `param_2 + 0x2f60` and set `+0x723` on the subdevice. That
is an address-programming control path (bad-page/retired-page or scrub-address
style), not an enable/training sequence: it is not installed in the device/FB
HAL table and it does not run from the FB HAL install. Its exact feature name
must be established when that class is ported; it is out of B2.

**Remaining `0x118xxx` PFB-config constants** (`_nv0344xxrm`, `_nv040181rm`,
…, all outside the 925-function closure) belong to FIFO/LTC and RM-control
classes and are likewise not part of FB init.


### B2.5 B2 conclusion and the port decision

- **FBPA enable / per-FBPA init / MC / BB config: verify-only, like B1.**
  Silicon agrees: probes #1–#3 read a valid per-FBPA `CSTATUS` sum
  (`0x11020c` + `0x11120c` = 2 GiB) and `PMC_ENABLE` already programmed before
  any `nvidia_rs` BAR0 access, i.e. devinit trained memory. The driver must
  inherit this state, not recreate it. The ClockManager's FBPA *timing* writes
  (§B2.4b) do not change this: they are clock programming and are deferred to
  the clock phase with the rest of the ClockManager HAL.
- **VRAM geometry publish:** Phase A's negative result is corroborated from
  the table side: the GK107 row set contains no accepted register-sizing
  method for this chip (the max-address reader `_nv030508rm` at `0x1183a4` is
  not installed anywhere in the GK107/GM107/GP107 tables), so our CSTATUS-sum
  sizing arm remains the only path and needs no 470 write parity.
- **MMU plumbing:** the six constant PFB writes are MMU/L2 setup that Phase C
  (UVM) and the existing Maxwell pre-GSP path already cover; port them there,
  not here.
- **Open for B5:** whether 470 ever *re-runs* devinit on Kepler (the
  `RMExecuteDevinitOnPmu` BIT token, and `_nv023448rm`/`_nv023351rm` which
  read/modify `0x2240c` bit 1). That is PMU/Falcon work, not PFB/FB register
  programming, and does not change the B2 write set.

**Next B2 action:** no new silicon probe is required for the absence result.
The only B2 register reads worth logging are the state we now know we inherit
(`0x100c80` MMU ctrl, `0x100cac`/`0x100cb0` atomic cap, `0x100c10` flush
buffer, `0x100800` config field); fold them into the B3 SEC2 probe so one
hardware round covers both.

## Phase B3 — SEC2 presence on GK107 (2026-12-08) `[D]`/`[O]`

### B3.1 The SEC2 object chain and why presence decides it
`_nv003164rm` (SEC2 HAL ctor, bases `0x87000`/`0x87600`, installs
`_nv037334rm`/`_nv037335rm`) is registered unconditionally from the
`.rodata` object-type registry (`{size 0x1348, desc 0x28c40800}`), reached
through `_nv002918rm` ← `_nv003649rm` (SEC2 object ctor) ← thunk
`_nv003377rm`. Registration is not instantiation: the ctor runs only when an
engine object for class `0x28c40800` is constructed from the device
enumeration, and every SEC2/ACR call site is additionally gated by the
presence predicate.

`_nv013774rm` (installed at OBJGPU+0x568 for `w12 & 0x1f` in {0,1}) returns
`(bitmap >> 38) & 1` for class `0x28c40800`, where `bitmap` is the u64 at
`_nv000597rm[OBJGPU+0xcf4] + 0x3f8 + 0xbf0`. The block is allocated and filled
by `_nv040615rm` (`_nv035313rm(0x22240)` at 0x7421b8, the module's only store
into `_nv000597rm`: `mov %r13, 0x0(,%rax,8)` at 0x7421df) and `_nv027657rm`
(zero + descriptor init). `_nv013774rm`'s other source (`w12`=1) is the PTOP
cache `*(OBJGPU+0x1fc0)+0x438`; both sources describe the same enumerated
hardware.

### B3.2 GK107's engine table has no SEC2 row
`_nv003107rm` installs the engine-list getter at OBJGPU+0x838 from chipinfo
w10 (u16 at chipinfo+0x10). GK107 is `w10 = 0x11`, so `w10>>5 == 0` and
`(1 << (w10 & 0x1f)) & 0xfb8000 != 0` (bit 17) select **`_nv020449rm`**
(0x3d2ec0) — *not* `_nv020452rm`, whose 17-row table (SEC2 at row 15) belongs
to the `w10>>5 == 1, (1<<w10)&0x3e000` family. This corrects the earlier
working note. `_nv020449rm` returns 8 rows of 24 bytes
`{flags, descriptor, rm_type, globals_index, name_ptr}` at .data `0xa91300`:

  row flags desc      rm_type globals  engine
  0   00    d334df00  28      4a       GRAPHICS
  1   03    793ceb02  18      12       CE2
  2   08    718b3d00  03      0a       0x718b3d00
  3   09    40446900  04      0d       0x40446900
  4   0a    8f99e100  05      38       NVDEC
  5   0b    e97b6c00  0b      1d       NVENC
  6   01    793ceb00  16      10       CE0
  7   02    793ceb01  17      11       CE1

No `0x28c40800` and no globals index 38 appear anywhere in it.

### B3.3 Silicon agrees exactly
A read-only userspace BAR0 read (`gists/kepler_bar0_read.py`, nouveau still
bound, no unbind, desktop running; control reads reproduce probe #5) returns
eight device chains at `NV_PTOP_DEVICE_INFO` 0x22700 with
`(CLASS>>2)&0x1fffffff` = {0,1,2,3,8,9,10,11} — exactly the flags column
above, 0 → GRAPHICS, 1 → CE0, 2 → CE1, 3 → CE2, 8 → 0x718b3d00,
9 → 0x40446900, 10 → NVDEC, 11 → NVENC, then 0. No SEC2 device is
enumerated. FALCON_CPUCTL at the SEC2 window 0x87100 reads `0xbadf1100`
(sixth independent read: probes #1–#5 plus this one), while FECS/GPCCS/PMU
read `0x20`. A scan of every window 0x84100..0x8a100 stride 0x1000 finds
falcons at 0x84000/0x85000/0x86000 (the other families' layout, not this
card's SEC2) and holes at 0x87000/0x89000.

### B3.4 B3 conclusion — verify-only
SEC2 is not instantiated on GK107M, so there is no SEC2 boot sequence to
port. 470's SEC2/ACR code is unreachable on this chip (no engine object, and
the presence bit is clear), matching the existing "ACR not supported" stance
for the Kepler-era legacy path. Kepler GR firmware is the host-pushed
FECS/GPCCS load of B4; `firmware_pack.rs::request_legacy` stays a refusal for
Kepler. No 470 write parity is owed here. B2's inherited-state reads are
recorded in the same round (`0x100c80` = 0x00208000, `0x100cac` = 0x018554e2,
`0x100cb0` = 0x20000006).
Evidence: `device-info-gk107.txt`, `bar0-b3.txt`.

## Phase B4 — FECS/GPCCS firmware load REA (2026-12-08) `[D]`

Method note: all liveness/reference claims here use the corrected
[`gists/nv470_refgraph.py`](../../gists/nv470_refgraph.py) — the reference /
call graph over all three `.rela` sections, named + section-relative (PC32
target = `S+A+4`; 32S/64 data stores = `S+A`). Slot-installation claims are
double-checked with [`gists/kepler_hal_slots.py`](../../gists/kepler_hal_slots.py)
(Unicorn HAL-slot emulator) at GK107 chip words `w10=0x11 w12=0 w14=14`.
Ghidra decompiles are not authoritative for function boundaries in this
region — see B4.6.

### B4.1 The GK107 falcon loader is `_nv020000rm`, installed at slot 0x238

`_nv020000rm` (0x47b790) is the host-push FECS/GPCCS loader. It has exactly
**one** reference in the whole object: the 32S store at `.rela.text` 0x8e1704,
inside `_nv003104rm` (0x8e1510, 7346 B — the real falcon/GR HAL method-table
installer), a `movq $imm32, 0x238(%rdi)` behind a chip-class mask; bit 17
(GK107 `w10 = 0x11`) is inside the mask, so the store fires. Emulator run
`kepler_hal_slots.py _nv003104rm 0x11 0 14` (74 stores, rc=0x20000) confirms
slot `0x238` ← `_nv020000rm` on GK107. `_nv020000rm` is never called
directly; it runs only via vtable dispatch through slot 0x238.

Register protocol (`_nv020000rm`, window base from `_nv000299rm` + `0x1c80`):

1. read the IMEM bound from `0x409620`;
2. `0x4091c0 = 0x1000000`, then push the DMEM segment array (`param_1+0x450`,
   count `+0x458`) dword-by-dword to `0x4091c4`, accumulating the total into
   `+0x464`;
3. `0x409180 = 0x1000000`, `0x409188 = 0`, then push the IMEM segment array
   (`param_1+0x440`, count `+0x448`) dword-by-dword to `0x409184`,
   accumulating into `+0x460`, and every 64 entries writing a block counter
   (`& 0xffff`) to `0x409188`;
4. zero-pad IMEM (push `0` to `0x409184`, bumping the block counter at block
   boundaries) up to the bound from step 1;
5. `_nv032174rm` status check on both totals, `_nv020148rm` on the sub-object
   at `+0x200`, then `0x409100 = 2` to run the falcon; return 0.

Kepler firmware is host-pushed and **unsigned** — there is no signed-bundle
machinery in this path (contrast the Maxwell+ GSP flow). The segment arrays
at `param_1+0x440..0x458` must be filled **before** the call; the producer is
not yet identified (open item B4.7).

### B4.2 GK107 falcon slot map (emulator-confirmed)

`kepler_hal_slots.py _nv003104rm 0x11 0 14`:

| slot | value | note |
|------|-------|------|
| 0x238 | `_nv020000rm` | host-push loader — the only load path on GK107 |
| 0x240 | `_nv020133rm` | no-op on disk |
| 0x2f0 | `_nv020130rm` | stub returning `0x56` (NOT_SUPPORTED) |
| 0x1f0 / 0x1f8 | **not installed** | ctrl handlers dispatching here would fault |

The `_nv020001rm`×2 / `_nv020132rm` / `_nv020131rm` family in `_nv003104rm`
are mutually-exclusive per-chip paths that do not fire on GK107.

### B4.3 The load is triggered by runtime RM control calls, not adapter init

The only callers of slot `fn[0x238]` are two control-call handlers:
`_nv040160rm` (call site 0x38dd9) and `_nv040156rm` (0x392f7), both
`mov 0x1b0(%rax),%rdi` + `mov 0x238(%rdi),%rax` + retpoline call. The
`_nv04015x`/`_nv040160` family shares a uniform handler shape:

1. `_nv009937rm(pDev, keyA, keyB, &A, &B)` — two-key control-object lookup;
2. require `*A+0x3b8 != 0`, else return `0x56` (NOT_SUPPORTED);
3. read the target object at `A->0x1b0`;
4. branch on flags at `B+0xe39` / `B+0x2d84` / `B+0xe3a`;
5. indirect dispatch to `fn[0x1f0]` / `fn[0x1f8]` / `fn[0x238]` / `fn[0x2f8]`.

`_nv040159rm` additionally requires `param_2[2]` to be a power of two, else
`0x1f`. `_nv040156rm` also calls `fn[0x2f8]` (edx=1) and `fn[0x1f8]` (edx=0);
`_nv040160rm` also calls `fn[0x1f0]` — slots 0x1f0/0x1f8 are not installed on
GK107 (B4.2), so those branches would fault if reached; they sit behind the
B-flag gates. The dispatch table at `.rodata` 0x1428310–0x1428458 holds five
real keys (`5`, `0x1090f10101`, `0x20090f10102`, `0x2090f10103`,
`0x2090f10104` → `_nv040158-160-159` / `_nv040156rm` / `_nv03736rm`);
`0x11890f10106` is reloc-overwritten garbage. The table readers are not yet
identified (open item B4.7).

Consequence: 470 loads FECS/GPCCS firmware via runtime RM control calls, not
unconditionally at adapter init. The firmware segment arrays must be uploaded
to the target object (`A->0x1b0`, fields `+0x440..0x464`) before the load
call. The control object comes from the `_nv003722rm` factory chain (allocates
0x408 B, vtable `_nv040153..161rm` family at +0x320..0x358; sole caller
`_nv003450rm` @ 0x7655c0).

### B4.4 ACR — resolved by B3, no new REA owed

GK107 has no ACR and no SEC2: the SEC2 presence predicate (`_nv013774rm`,
`(bitmap>>38)&1` for class `0x28c40800`) is clear on this chip, silicon
enumerates no SEC2 device, and 470's SEC2/ACR code is unreachable (B3.1/B3.4,
cited — not re-derived here). No symbol named "acr" exists in 470's symtab.
`legacy_hal.rs::acr_firmware_bundles() -> None` for Kepler is therefore
correct; the rationale comment was upgraded from "not yet REA-ported" to
"silicon-verified absent (B3)".

### B4.5 Resolved references and corrections

- **`_nv022936rm` (0x4541c0) is a size/pointer getter, not a blob:**
  `movl $0x29,(%rsi)` (writes size 0x29 = 41 to the caller's output) +
  `mov $.rodata+0x13e1be0,%rax` (32S reloc @0x4541c9) + ret. Exactly one
  reference: 32S @0x8b5a88 in `_nv003117rm` → slot `0x6f0` store, guarded by
  `esi = 1 << w10` + `test $0xfb8000` (0x8b5a6a–0x8b5a7b). Bit 17 **is** set
  in `0xfb8000` (the `0xB0000` nibble covers bits 16/17/19), so the store
  **fires** on GK107 — emulator-confirmed (`_nv003117rm` at `0x11 0 14`,
  with chipinfo wired through `obj+0x90`: `0x6e8` ← `_nv022931rm`, `0x6f0` ←
  `_nv022936rm`, `0x6f8` ← `_nv022961rm`). An earlier note claimed the 0x6f0
  store "appears not to fire"; that was a bit-arithmetic error, corrected
  here. The blob at `.rodata+0x13e1be0` (file 0x1E98D80) is 41 bytes of
  zeros; its semantics (placeholder vs. real descriptor) are unresolved, and
  no reader of slot `0x6f0` has been identified (open item B4.7).
- **Catalog slot 0x6f8 nuance:** the `_nv022971rm` store at 0x8b6fc4
  (guard `test $0x20,%al`, w12-derived; GK107 `w12 = 0`) does not fire — the
  earlier "catalog slot NOT installed" decision holds for `_nv022971rm`.
  The slot itself is not empty on GK107: it receives `_nv022961rm` via the
  0x8b5ae2 store (GK107 takes the `w10>>5 == 0` branch at 0x8b5a99, guard
  `(1<<w10) & 0x38000` ≠ 0 — bit 17 set).
- **`_nv036857rm`/`_nv036858rm` cluster is NOT the FECS path:** `_nv036858rm`
  (0x20, 26 B) merely stores `_nv036857rm` into `+0x20` of an object; its 18
  refs are the `_nv0398xx` ctor family + four `.rodata` 64-bit stores.
  `_nv036857rm` (0xd20, 7757 B) is a per-chip engine-method-table patcher over
  `*(param_1+8)` (chip word `+0x530`, slots 0x38..0x520, `_nv036xxx` handlers
  + `_nv027286rm` stub-validation returning 0x56). Its slot-0x238 store
  (`_nv036467rm`, GM200-only word range `[0x1c040000,0x1c050000)`) is an
  offset collision with the falcon-loader table, not FECS.
- **`_nv002200rm` (0x761bd0) is generic infra:** a 21-byte retpoline
  tail-call thunk (`jmp __x86_indirect_thunk_rax`, PC32 reloc @0x761be1
  addend -4), referenced only from `.rodata` method tables
  (0x1421638..0x1427708). Not B4-specific.

### B4.6 Methodology: Ghidra decompile boundary artifacts

Two confirmed artifacts in this object: `_nv002200rm.c` (bad-data halt) and
`_nv002876rm.c` (36.6 KB — the opening matches the real ~72 B helper at
0x8e33c0, but the body, including the `0x238 ← _nv020000rm` store, belongs
to the `_nv003104rm` region per reloc truth). The real `_nv002876rm` sets
`obj+0x200=obj`, `+0x1f8=obj+0x198`, `+0x1f0=obj+8` and tail-calls; it does
NOT install a method table and does NOT touch `+0x440..0x464`.
Reloc/refgraph + objdump headers are authoritative; never cite a Ghidra
decompile for liveness/attribution without a reloc cross-check.

### B4.7 B4 open items

- Who fills `_nv020000rm`'s segment arrays (`param_1+0x440..0x464`)?
  `_nv002876rm` ruled out; `_nv002090rm` / `_nv023894rm` / `_nv003450rm`
  not yet read as producers.
- Boot-time vs runtime trigger: who issues the control calls that read the
  5-key dispatch table? (Readers not identified.)
- Semantics of the 41-zero-byte blob at `.rodata+0x13e1be0`, and who reads
  slot `0x6f0`.
- Whether Kepler needs a firmware pack at all: `firmware_pack.rs::request_legacy`
  stays a refusal until 470 says otherwise (B4 shows host-push unsigned
  segments; no signed-bundle machinery found in the GK107 path).

## B8 Display bring-up REA (2026-12-09)

Target: `nvidia_rs_modeset.ko` must expose a DRM card and fbdev console on the
GK107M (`10de:0fe9`) in `0000:01:00.0`. This section records the 470 display
class/table facts needed by `DisplayProfile::for_chip`, `is_display_rm_class`,
and `DispChannelClass`.

### B8.1 `_nv028841rm` (`0x275340`) — display class → ordinal

Full decode:

1. `param_3 == NULL` → `0x1f` (`NV_ERR_INVALID_ARGUMENT`).
2. Map `disp_class` to ordinal: `0x9170→0`, `0x9270→1`, `0x9470→2`,
   `0x9570→3`, `0x9770→4`, `0x9870→5`; anything else → error
   (`0x4f61000` log key, status `0xefb0da6`).
3. Load the engine tag from the table via `.rodata + 0x13589c4`
   (file `0x1e1fb64`).
4. Scan the engine array: count at `+0x60`, stride `0x58`, tag at `+0x54`.
   `count == 0` → `0x4d00000`; no match → `0x4f61000`.
5. On match call `(r13->0x1d0)->vtable[0x6c8]`, return `0`.

The table is `6 × 8 B {u32 class, u32 engine_tag}` at file `0x1e1fb60` =
vaddr `0x13589e0`:

| class | tag |
|---|---|
| `0x9170` | `0x210` |
| `0x9270` | `0x220` |
| `0x9470` | `0x240` |
| `0x9570` | `0x250` |
| `0x9770` | `0x270` |
| `0x9870` | `0x280` |

The reloc addend is `0x13589c4`, not the table base: vaddr `0x13589e4` is the
**tag column** (table `+4`). There is no separate tag array. GK107's display
class is therefore `0x9170` (ordinal 0) and its SFUSER sibling is `0x9171`.

### B8.2 `_nv000756rm` (`0x9be500`) — display-class selector

Candidate table at vaddr `0x14671a0` (file `0x1f2e320`), `{class, cap_mask}`:

| class | mask |
|---|---|
| `0x987d` | `0x800` |
| `0x977d` | `0x400` |
| `0x957d` | `0x200` |
| `0x947d` | `0x100` |
| `0x927d` | `0x80` |
| `0x917d` | `0x40` |

The scan loop is at `0x9be5e6`, the dispatch at `0x9be690+`, per-class tails at
`0x9bec1e–0x9bed65`. `_nv000741rm` re-reads `0x300` and reaches `0x917d` at
`0x9bfb65`. So GK107's core channel class `0x917d` has cap-mask bit `0x40`,
which is exactly the value the Rust `DisplayProfile` now exposes.

### B8.3 Registration and descriptor tables (470)

The control/object registration table is **stride 12** `{class u32,
paramSize u32, flag u32}`, anchored at `0x9010` (file `0xa60d64`) — the earlier
"stride 16 at vaddr `0xa60c50`" note was wrong. Kepler-relevant entries:

| class | paramSize | flag |
|---|---|---|
| `0x9170` | 0 | 0 |
| `0x9171` | 0 | 0 |
| `0x917a` | `0x10` | 1 |
| `0x917b` | `0x10` | 1 |
| `0x917c` | `0x20` | 1 |
| `0x917d` | `0x20` | 1 |
| `0x917e` | `0x20` | 1 |
| `0x0073` | 0 | 0 |
| `0xc372` | 0 | 0 |

The descriptor table is stride `0x38`, `{class@+0x10, flag@+0x20, kind@+0x34}`;
the SFUSER classes `0x9171/0x9271/0x9471/0x9571/0xc371/0xc671` are all
`flag 0, kind 3`, and the doorbells `0xc361/0xc461/0xc561` are `flag 1, kind 3`.
(The alternating kind offsets seen while walking the table are an open item, not
a second table.)

### B8.4 GK107 display profile (implemented)

`DisplayProfile::for_chip(Kepler, 7)` now returns:

- `disp_class = 0x9170`, `sf_user_class = 0x9171`, `capabilities_class = 0`
- `core_channel_class = 0x917d`, `window_channel_class = 0x927c`,
  `window_imm_channel_class = 0x917b`, `cursor_channel_class = 0x917a`,
  `overlay_channel_class = 0x917e`
- `max_heads = 4`, `max_sors = 4`, `max_windows = 0`, `is_nvdisplay = false`

`max_heads = 4` is observed on the exact part: on `mbp113` the bound nouveau
driver registers four DRM CRTCs (`crtc-0..3`) for `0000:01:00.0`, and the
internal panel is on this GPU (`card0-eDP-1`, 2880x1800, `enabled`). `max_sors`
uses the same EVO limit as Maxwell/Pascal; `max_windows = 0` because
pre-NVDisplay has no compose-window resource.

GK104 (impl 4) and GK106 (impl 6) fall through to `for_family(Kepler)` and keep
`disp_class == 0`, so `is_supported()` stays false and the boot path stays
refused. GK110-class archs (`0x0f`/`0x10`) are not PCI-admitted and are not
mapped by `arch_family_from_boot0`.

### B8.5 Boot identity → family

`PMC_BOOT_0` packs `{arch:8, impl:4}`; the 9-bit field is `arch << 4 | impl`.
GK107 silicon reads `PMC_BOOT_0 = 0x0e7290a2` → `arch = 0x0e`, `impl = 7`,
packed `0xe7`. `arch_family_from_boot0` now maps `0x0e0..=0x0ef` to
`ArchFamily::Kepler`; the existing `from_boot42_arch(0x0e)` already did.

### B8.6 Retracted lead

`_nv025644rm` (`0x501d30`) is **not** `NV0073_CTRL_CMD_SYSTEM_GET_NUM_HEADS`.
It is a 0x40-byte helper installed at `_nv003119rm` vtable `+0x520` by the
32S reloc at `0x8e9b27`; it returns `1` for `param_3 <= 0xe` and logs then
returns `0x1f` above that. The head count is produced by the display object at
runtime, and on this part the DRM CRTC count is the authoritative 4. The Rust
`count_heads` helper remains a faithful implementation of the
`NV0073_CTRL_CMD_SYSTEM_GET_NUM_HEADS` request/response shape (12-byte params,
`flags & 1` selects active-only), which is what the KMS caller consumes.

### B8.7 Live bring-up: `card0` + `fb0` on GK107M (2026-12-09) `[O]`

The standalone stack now reaches the framebuffer/console milestone on the real
GK107M (`10de:0fe9`, `0000:01:00.0`, subsystem `106b:0135`), with
`runtime_engines=0`. Order matters and was learned the hard way: stop the
desktop **and** the user session, unbind nouveau, then load
`nvidia_rs`/`nvidia_rs_modeset`/`nvidia_rs_drm` (see
`reports/incident-2026-12-09-mbp113-probe7-reboot.md`). Evidence:
`live-probe-7-drm.log` (first success, before the vblank-list fix),
`live-probe-8-drm.log` (clean re-run after it) and
`live-probe-9-console.log` (console pixels, below).

Observed, in the order the stack reaches it:

1. **Attach/display fuse.** `nv_rs_gpu_first_open` runs the pre-GSP attach
   probe (`gpu_needs_attach_registers` is true because the fused part is
   pre-GSP and no fuse value is cached yet). `PMC_BOOT_0 = 0x0e7290a2` is
   read, the Kepler arch range maps it, and the display fuse registers are
   read; `(fuse & 1) == 0`, so `configure_live_display` is called. No
   `-EOPNOTSUPP` from `boot_maxwell_pascal_pre_gsp_inner` is hit at
   `runtime_engines=0`: the DRM path enters through
   `nv_rs_modeset_open_gpu` → `nv_rs_rmapi_kernel_open_gpu`, which opens the
   RM API state and reads the attach registers directly.
2. **Caps.** `query_gpu_caps` yields the GK107 profile: `display_present=1`,
   `max_heads=4`, `max_sors=4`, `max_windows=0`, `is_nvdisplay=false`,
   `core_channel_class=0x917d`, `window_channel_class=0x927c`.
3. **Connectors.** `configure_live_display` passes `connected = 0` for
   Kepler, so `GET_SUPPORTED` reports no physical connectors and
   `has_physical_connectors` stays false. `kms_query_connectors` therefore
   takes the `virtual_display` fallback: one DP connector backed by
   `nv_rs_virtual_edid` (preferred mode 1440x900; the panel is 2880x1800 on
   eDP via nouveau, but no DCB/EDID read path is written for Kepler yet).
4. **DRM.** `nvidia_rs_drm.ko modeset=1 fbdev=1` registers `card0` with 4
   CRTCs (one active), 8 planes, 1 connector, and `nvidia-drmdrmfb`; fbcon
   takes over (`fbcon: nvidia-drmdrmfb (fb0) is primary device`, then
   `Console: switching to colour frame buffer device 180x56`).
   `/proc/fb` = `0 nvidia-drmdrmfb`; `fb0` is `1440x900`, stride 5888,
   32 bpp. A userspace `FBIOGET_FSCREENINFO`/`FBIOGET_VSCREENINFO` + `mmap`
   write/readback succeeds (`smem_len = 5300224`).
5. **Console output really renders.** The fbdev was blanked at probe time
   (`/sys/class/graphics/fb0/blank` = 4, POWERDOWN); unblanking it redraws
   the console into the framebuffer. A snapshot of the whole 5,300,224-byte
   `fb0` mapping already contained 83,928 nonzero bytes, and writing
   `KEPLER-CONSOLE-…` to `/dev/tty0` changed 2,556 bytes in that mapping.
   fbcon therefore draws through our fbdev/fb0, not into a detached buffer.
   (`live-probe-9-console.log`; the probe's own `console render OK` line
   requires both a non-blank initial console and a nonzero diff.)
6. **Scanout is still emulated.** Because `has_physical_connectors` is false,
   `kms_hw_commit_head` returns 0 before touching `dev->disp_bar0`: no Kepler
   Core/Window/Cursor register is written, and the connector is the virtual
   DP. `drm_crtc_vblank_on/off` and the atomic flushes are still driven, so
   the DRM/vblank machinery is exercised, but the pixels never leave system
   memory. This is the deliberate milestone floor, not real scanout.

Two DRM-level findings from the run:

- **Synthetic vblank delivery was late during fbcon takeover.** The modeset
  module already has a mode-rate `delayed_work` that calls the DRM vblank
  callback for virtual displays (`kms_vblank_work_fn`,
  `kms_vblank_delay_jiffies` from `{htotal,vtotal,clock}`). The callback
  walked `nv_rs_drm_devices`, but `nv_rs_drm_register_gpu()` added the device
  to that list *after* `nv_rs_drm_setup_fbdev()`. fbcon's takeover commit
  therefore armed a vblank event and then waited 100 ms in
  `drm_atomic_helper_wait_for_vblanks()` with no device to deliver it,
  producing `[CRTC:39:crtc-0] vblank wait timed out` twice at init (and once
  more on a later fbcon switch). Fix: publish the device in
  `nv_rs_drm_devices` between `drm_dev_register()` and
  `nv_rs_drm_setup_fbdev()`. Probe #8 re-ran the full sequence with the fix
  and reports `no vblank wait timeout`; the console handover completes
  without any `WARN`/`Oops` and `taint` stays `12801` before and after.
  Nothing else in the commit path changes.
- **`pixel format with alpha exposed but blend mode not setup`** is printed
  once per primary plane by `drm.ko` because the plane format list contains
  ARGB/ABGR variants while no `blend_mode_property` exists. It is a
  `drm_warn`, not a `WARN_ON`, and it matches the driver's actual behaviour
  (the atomic update path ignores per-pixel alpha; XRGB is what fbcon uses).
  It is left as-is until a Kepler window blend path exists.

## B9.0 — live display baseline (2026-12-09)

Read-only BAR0 snapshot + EDID + VBIOS/DCB captured with nouveau bound; raw
files and full decode in
[`display-state/B9.0-FINDINGS.md`](display-state/B9.0-FINDINGS.md). The facts
that constrain B9:

- **Head 0 is already scanning the panel mode.** `0x640414 = 0x073c0be0` →
  htotal 3040 / vtotal 1852, exactly the EDID DTD of the 2880x1800
  `Color LCD` panel (pclk 337.75 MHz, 59.99 Hz); `0x640418/1c/20` carry the
  matching sync/blank ends; `0x640450 = 0x1421a7f0` = 337.62 MHz;
  `0x640404 = 0x150` → 24 bpp; `0x640408 = 0x31ec6000` is the fixed
  `HEAD_SET_CONTROL` magic (`head907d_or`). Heads 1..3 are idle.
- **eDP is SOR2.** `SOR_SET_CONTROL` `0x640240 = 0x00000801` → DP protocol,
  head field 1 (= head 0), and the SOR2 link block `0x61d000..0x61d138`
  carries a trained 4-lane link (`0x25252525` lane drive); the SOR2 power
  control `0x61d004 = 0x00000001` is normal-power-on. (`0x617010 =
  0x00200000` is a per-head register, not SOR power — see B9.1.) SOR0 is
  off; SOR3 is half-initialised but not trained.
- **Core class** is `0x917d` at `0x610000` (`0x917d0210`), and the display
  instance pointer is live at `0x610010 = 0x007fa109`.
- **DCB (VBIOS 93184 B, sha256 `923ed77f…`)** has six real outputs: DP on
  SOR2 (internal eDP, i2c 11), DP on SOR0 (i2c 13), TMDS on SOR0 (i2c 1),
  DP on SOR3 (i2c 12), TMDS on SOR3 (i2c 0), TMDS on SOR1 (i2c 6). `or` is a
  bitmask (bit *n* = SOR*n*), confirmed against `Dcb4xDeviceEntry`.
- **New observable to chase:** probe #9's dmesg contains a driver-caused
  `drm_atomic_helper_wait_for_vblanks` WARN (the fbcon commit waits for a
  vblank the virtual connector never emits). It must go away once Kepler
  vblank IRQs are wired (B9.4); it is not the i915 taint.

## B9.0b — post-unbind decision capture (2026-12-09)

One unbind of nouveau (desktop and user session stopped, no module loaded),
read-only BAR0 snapshots at `now`, `+2 s`, `+5 s`, then nouveau rebound and
the panel restored. Raw files and the full table are in
[`display-state/B9.0b-FINDINGS.md`](display-state/B9.0b-FINDINGS.md).

**Result: nouveau's remove path tears the scanout down.**

- Cleared on unbind: head0 output resource (`0x640404: 150 → 0`), control
  (`0x640408: 31ec6000 → 21ec4000`), raster (`0x640414: 073c0be0 → 00050008`,
  never `00000000`), sync/blank ends, pixel clock (`0x640450: 1421a7f0 → 0`),
  SOR2 `SET_CONTROL` (`0x640240: 0801 → 0`), the core-channel method shadow,
  base-channel control words and parts of the SOR2 link block.
- Survives unbind: display core class (`0x610000 = 917d0210`), the SOR2
  normal-power field (`0x61d004` bit 0 stays 1; bit 28 becomes 1, a status
  bit neither nouveau nor 470 reads), the trained lane drive
  (`0x61d110..0x61d120 = 50505050 / 25252525 / 80 / 0f0f0f0f`), and the
  panel stays powered/lit. Three snapshots are stable, so this is a settled
  state. The B9.0b capture did **not** include SOR2's clock register
  (`0x613300`); a separate bound read gives `0x03a90040`, and B1 programs it
  explicitly rather than assuming it survived.
- Rebind restores every cleared field to the B9.0 value and `card0-eDP-1`
  returns `enabled`/`On`.

**Consequences.** Warm handoff (Path A) and "retarget the live head"
(Path D) are dead — there is no scanning head to retarget. The cheap first
real-scanout path is **B1 restore-from-snapshot**: re-program only what the
unbind cleared (head timing/control/pclk, `SOR_SET_CONTROL`, core/base
channel init, base image surface) using the B9.0 values, leaving the surviving
SOR power/lane drive/PLL/panel state alone. **B2 full cold init** remains the
durable deliverable (power cycle, reset, fresh boot). Path C (external
DP/TMDS) is independent of panel power/AUX.

Two residual observations for REA, not to be encoded as guesses:

- Unbound `0x640408 = 21ec4000` also appears at `0x617408` in the bound
  state; the rebind writes `31ec6000` (`head907d_or`). 470 must say what the
  pre-write value means.
- `0x6101d4` reads `00011100` immediately after a fast rebind and `0` once
  the modeset settles — a post-bind dump before fbcon/modeset is not the
  restored state.

## B9.1 — EVO head/SOR/base method map and the B1 restore sequence (2026-12-09) `[A]`/`[D]`

Sources: open nouveau v6.12 `disp-gf119.c`, `disp-gk104.c`, `dispnv50/{head907d,
base907c,core507d,sor907d}.c`, `include/cl907x.h`, `nvkm/{nv50,gf119}.c`, plus
the 470 functions `_nv038395rm`, `_nv038479rm`, `_nv038377rm`,
`_nv038477rm`, `_nv018396rm`, `_nv018218rm`, `_nv018114rm`. Wire values are the
B9.0/B9.0b captures. No register below was written by B9.1.

### B9.1.1 Corrected address map

`nv50_ior_base(ior) = ior->id * 0x800`; head/DAC/SOR blocks are dense. The
B9.0 snapshot only covered part of the map, which produced two mislabels now
fixed in `B9.0-FINDINGS.md` / `B9.0b-FINDINGS.md`:

| block | formula | GK107 instance |
| --- | --- | --- |
| head clock (rgclk) | `0x612200 + head*0x800` | head0 `0x612200` |
| SOR clock / DP links | `0x612300 + sor*0x800` | **SOR2 = `0x613300`** |
| SOR power/link | `0x61c000 + sor*0x800` | **SOR2 = `0x61d000`** |
| SOR DP ctrl | `0x61c10c + loff` (`loff=sor*0x800`, `+0x80` for link 2) | `0x61d10c` |
| head caps/per-head block | `0x616000 + head*0x800` | `0x616010 = 0x00200000` on all heads |
| SOR clock (nv50 path, unused here) | `0x614300 + sor*0x800` | — |

- **`0x617010` is not SOR power.** `0x616000 + head*0x800 + 0x10` reads
  `0x00200000` identically on heads 0..3, bound and unbound; `nv50_disp_init`
  copies `0x616100 + head*0x800` into the per-head cap registers
  `0x610190 + head*0x10`. It is a read-only capability word.
- **SOR2 power is `0x61d004`** (`0x61c004 + 2*0x800`). Fields, from
  `nv50_sor_power` and the 470 `_nv038479rm`: bit 0 = normal power,
  bit 16 = `pu`, bit 17 = `data`, bit 31 = write-in-progress (self-clears).
  Bound `0x00000001`. Unbound `0x10000001`: bit 0 is still 1, bit 28 is a
  status bit that neither nouveau nor 470 reads or writes. The 470 power
  sequence is: wait bit 31 clear in `0x61c004+soff`; mask-write
  `0x80000001 = 0x80000001`; wait bit 31 clear; wait bit 28 clear in
  `0x61c030+soff`.
- **SOR2 clock is `0x613300 = 0x03a90040`** (bound). `gf119_sor_dp_links`
  writes `clksor` at bits 22:18; `gf119_sor_clock` writes `div2` bits 11:8 and
  `div1` bits 3:0. Decode: `clksor = 0xa` (DP 2.7 Gb/s), `div1 = div2 = 0`,
  and bit 6 set (not written by nouveau's clock helper — an observed PLL
  enable bit; B1 copies the whole observed word). The earlier "SOR2 PLL =
  `0x612300`" note was SOR0's register.

### B9.1.2 Core channel window (class `0x917d`)

`gf119_disp_core` / `gk104_disp_core` have `ctrl = 0`, `user = 0`, so the core
channel method window is `0x640000` and its shadow (`prev = -0x20000`) is
`0x660000`. Method offsets are the class method numbers; the window base is
*not* added:

| method | offset | live bound |
| --- | --- | --- |
| `SET_NOTIFIER_CONTROL` | `0x084` | `0x80000000` |
| `SET_CONTEXT_DMA_NOTIFIER` | `0x088` | `0xf0000000` |
| `GET_CAPABILITIES` | `0x08c` | `0xefffff7f` |
| `UPDATE` (`NV507D`) | `0x080` | interlock bits |
| head `i` block | `0x400 + i*0x300` | head0 `0x6404xx` |
| `SOR_SET_CONTROL(sor)` | `0x200 + sor*0x20` | SOR2 `0x640240` |

Head method order from `nv50_head_flush_set`: view → mode → core/base →
dither → procamp → OR. `head907d_view` writes `CONTROL_OUTPUT_SCALER`
(`0x460`), `VIEWPORT_SIZE_IN` (`0x4b8`), `VIEWPORT_SIZE_OUT`/`_MIN`/`_MAX`
(`0x4c0/4c4/4c8`); `head907d_mode` writes overscan `0x410`, raster
`0x414/418/41c/420/424`, default base `0x42c`, pclk `0x450/454/458`;
`head907d_or` writes `CONTROL_OUTPUT_RESOURCE` `0x404` then `CONTROL`
`0x408 = 0x31ec6000 | head<<25 | structure`.

Live decode of the bound head confirms the 2x scaler:

- `0x640414 = 0x073c0be0` → 3040x1852 raster (the panel's native mode).
- `0x6404b8 = 0x038405a0` → viewport in 1440x900.
- `0x6404c0 = 0x6404c4 = 0x6404c8 = 0x07080b40` → viewport out 2880x1800.
- `0x640404 = 0x150` → depth 5 = `BPP_24_444`, VSYNC negative.
- `0x640450 = 0x1421a7f0` → 337 619 952 Hz; `0x640454 = 0x00200000` →
  `CLK_CUSTOM`, not-driver = 0, hopping = 0.
- `0x640240 = 0x00000801` → `OWNER_MASK_HEAD0 | PROTOCOL_DP_A`.

So the bound scanout is a 1440x900 base surface upscaled to the 2880x1800
panel. B1 must reproduce both the raster and the viewport pair, not just the
raster.

### B9.1.3 Base channel window (class `0x917c`)

`gf119_disp_base` is `ctrl = 1`, `user = 1`, and
`nv50_disp_chan_user()` returns `0x640000 + user*0x1000`. A base channel is
created per head with `args.id = head` in `base507c_new_`, and
`nvkm_disp_chan` adds `args.id` to both the control and user ids
(`nvkm/chan.c`). Therefore:

| head | ctrl | user | arm window | shadow |
| --- | --- | --- | --- | --- |
| 0 | 1 | 1 | `0x641000` | `0x661000` |
| 1 | 2 | 2 | `0x642000` | `0x662000` |
| 2 | 3 | 3 | `0x643000` | `0x663000` |
| 3 | 4 | 4 | `0x644000` | `0x664000` |

Base methods, from `base907c_image_set` (order is significant):

```
SET_PRESENT_CONTROL(0x84) = BEGIN_MODE | MIN_PRESENT_INTERVAL
SET_CONTEXT_DMAS_ISO(0)(0xc0) = surface ctxdma handle
SURFACE_SET_OFFSET(0,0)(0x400) = surface origin >> 8
SURFACE_SET_OFFSET(0,1)(0x404) = 0
SURFACE_SET_SIZE(0)(0x408)     = width | height<<16
SURFACE_SET_STORAGE(0)(0x40c)  = block_height | pitch<<8 | memory_layout<<24
SURFACE_SET_PARAMS(0)(0x410)   = format<<8 | X1_AA | LINEAR | FRM
```

Bound head0 shadow `0x661400..0x661410` = `0001ba00 / 00000000 / 038405a0 /
00005a04 / 0000d100` → origin `0x1ba0000`, 1440x900, block-linear
(`layout=0`, `block_height=4`, `blocks=90` = pitch 5760/64), format `0xd1`
(`A2B10G10R10`, dithering to the 24-bpp link). For a linear framebuffer B1
uses `MEMORY_LAYOUT = PITCH` (bit 24), `block_height = 0`, and
`pitch = stride >> 8` — the exact `nv50_wndw_atomic_check_acquire` branch.

### B9.1.4 Channel control registers (gf119/gk104, not the nv50 block)

The `0x610200/04/08/0c` block in B9.0b is the nv50-era path and is idle on
this part. `gf119_disp_dmac_init` uses `0x610490 + ctrl*0x10`:

```
0x610494 + ctrl*0x10 = push       # target | addr>>8; 1=VRAM, 2=NCOH, 3=HOST
0x610498 + ctrl*0x10 = 0x00010000
0x61049c + ctrl*0x10 = 0x00000001
0x610490 + ctrl*0x10 |= 0x00000010
0x640000 + ctrl*0x1000 = suspend_put
0x610490 + ctrl*0x10 = 0x00000013
wait !(0x610490 + ctrl*0x10 & 0x80000000)   (2 s)
```

`gf119_disp_dmac_push` maps the pushbuffer target; a VRAM ring is the simplest
(`push = 1 | (vram_offset >> 8)`), and the ring bytes are written through
BAR1. Live bound core control is `0x610490 = 0x2d0b009b`,
`0x610494 = 0x00fecef3`, `0x610498 = 0x80010000`, `0x61049c = 1`; unbound it
is dormant. `0x640000` is the PUT register while running, and the saved
`suspend_put` while stopped (`gf119_disp_dmac_fini`).

### B9.1.5 Display instance RAMHT and window ctxdma

`0x610010 = (inst_addr >> 8) | 9`; live `0x007fa109` → instance at VRAM
`0x7fa10000`, size `0x10000` (`nvkm_gpuobj_new(0x10000, 0x10000)`), RAMHT at
its start, size `0x1000` (`nvkm_ramht_new(... 0x1000)`), 512 entries of
`{u32 handle, u32 context}`.

- Hash: XOR the handle in `bits=12` chunks, then `^ (chid << (bits-4))`;
  linear probe to the next free slot (`ramht.c`).
- Context for a window ctxdma (nv50 path, also 470's pre-NVDisplay path):
  `nvkm_ramht_insert(ramht, object, chid, -10, handle,
   chid << 28 | chid)` → `context = (obj_offset << 10) | chid<<28 | chid`.
- Handle: `NV50_DISP_HANDLE_WNDW_CTX(kind) = 0xfb000000 | kind`; nouveau uses
  `kind = 0` for pitch-linear and the framebuffer page kind for block-linear.
  `start = 0`, `limit = ram_user - 1`, target VRAM, access RDWR.
- The bound object is a 24-byte gpuobj (`gf119_dmaobj_bind`): `+0x00 flags0`,
  `+0x04 start>>8`, `+0x08 limit>>8`, `+0x0c..0x14 = 0`. For VRAM pitch:
  `flags0 = (kind<<20) | (page<<6) | 9`, `page = 0` (LP) on gf119/gk104.
- Unbind drops nouveau's RAMHT objects and the instance is freed, so B1
  allocates a fresh 0x10000 VRAM instance, builds its own RAMHT entry, and
  re-points `0x610010` before touching the channels.

### B9.1.6 B1 restore-from-snapshot sequence (derived, not yet run)

1. Map BAR0 `0x600000..0x670000` (display engine + channel windows) and BAR1.
2. Allocate/zero a 0x10000 VRAM display instance (64 KiB aligned, BAR1
   mappable) and a VRAM pushbuffer per channel; zero both through BAR1.
3. Write `0x610010 = (inst_vram >> 8) | 9`.
4. Build one 24-byte pitch ctxdma at instance `+0x1000` for the whole VRAM
   user range, insert its RAMHT entry with `chid = 1 + head`,
   `handle = 0xfb000000`, `context = (0x1000 << 10) | chid<<28 | chid`.
5. Program the core channel (`ctrl 0`) and every used base channel
   (`ctrl 1+head`) with the B9.1.4 sequence, `suspend_put = 0`.
6. Push, in order: base image methods (B9.1.3) onto the base pushbuffer;
   head viewport + mode + `CONTROL_OUTPUT_RESOURCE` + `CONTROL` and
   `SOR_SET_CONTROL(2) = 0x801` onto the core pushbuffer; then
   `UPDATE(0x80) = 0x2 << (head*4)` to arm the update.
7. Program SOR2 clock from the observed `0x613300` class fields (clksor 0xa,
   divs 0, bit 6), re-run the `0x61d004` power sequence, and leave the
   surviving trained lane drive (`0x61d110..0x61d120`) untouched. No AUX,
   no panel power, no link retrain.
8. Poll each channel's GET and the head/SOR state; never assume success from
   a kick alone.

Deliberately **not** done by B1: display init capability copies
(`0x610184`, `0x610190..`), supervisor interrupts (`0x61002c/0x610028`),
notifier/CRC objects, and the `0x610024` "steal from VBIOS" handshake. Those
belong to B2 full cold init. B1 is only valid immediately after a nouveau
unbind, with the panel still powered and the DP link still trained; it must
refuse to run if `0x610010`/SOR2 do not match the expected post-unbind state.

Open 470 questions recorded, not guessed: the meaning of bit 28 in
`0x61c004`; bit 6 of the SOR clock word; and why the unbound
`0x640408 = 0x21ec4000` differs from the written `0x31ec6000` in bits 28/13.

## Open items (require deeper REA before silicon claims)

Tracked as Phase A/B steps of [`PORT-PLAN.md`](PORT-PLAN.md):

- ~~ACR support on GK107 (`AcrFalconTarget`)~~ — **resolved (B3/B4.4):**
  GK107 has no ACR/SEC2; `acr_firmware_bundles() -> None` is correct
  (silicon-verified absent, B3.1/B3.4). FECS/GPCCS load (B4): host-push
  unsigned protocol decoded (B4.1–B4.3); still open: the segment-array
  producer, the control-call trigger, and the 41-byte blob semantics (B4.7).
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
- ~~Correct GK107 `SEC2` Falcon base~~ — **resolved (B3):** SEC2 is not
  instantiated on GK107. 470's GK107 engine table (`_nv020449rm`, 8 rows) has
  no SEC2 row, silicon enumerates no SEC2 device, and 0x87000 (the SEC2 base
  in the `{base,class}` table) is a hole. Verify-only; no SEC2 boot is ported.
