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

## VRAM sizing registers

- `_nv030508rm` @ `0x36a020`: reads `0x1183a4` (`NV_PFB_CSTATUS`), returns
  `(val << 20) - 1` (top address).
- `_nv031115rm` @ `0x359480`: reads `0x100ce0`, masks `val & 0xfffffc00`.
- `_nv030509rm` @ `0x3605f0`: reads `0x100ce0` and scales it; it is **not** the
  GK107 path (earlier revision of this note said it was — that is disproven):
  - `_nv003073rm` dispatches on the FB chip-info index (`chipinfo+0x10`, the
    HAL index). GK107 is `0x11`, and `0x11 >> 5 == 0`, so it takes the class-0
    path.
  - On that class-0 path the FB HAL vtable slot at `0x12e8` is explicitly
    `NULL` for GK107, so neither `_nv030509rm` nor `_nv030508rm` is installed.
    Both are installed only on the class-1 (`index >= 32`) path.
- `_nv030112rm` @ `0x883480`: the FB HAL slot at `0xdb8` that GK107 *does*
  get (`1<<17 & 0x1ffb8000 != 0`, `_nv003073rm` lines 35-38) is **2 bytes of
  machine code, `f3 c3` (`repz ret`)** — an empty no-op; the class-0 chips
  get no size handler there at all. (Its class-1 sibling `_nv030111rm` @
  `0x368760` decompiles to a PFB write/loop sequence on `0x17e2b4`, not a
  size query either.)
- **Dead code**: `_nv022908rm`/`_nv022909rm` (FBPA enable mask from
  `0x22438`/`0x22554`/`0x2243c` + fuse `0xff00006e`, cached at `pDev+0xe58`)
  are installed only by `_nv003116rm` @ `0x8b1f30` (slot `0x4d0`, class-gated
  variants), and `_nv003116rm` itself has **no callers and no pointer
  references anywhere in the object**: verified via `readelf -rW` across
  `.rela.text`/`.rela.data`/`.rela.rodata` and a raw 4-byte LE scan of the
  whole file (only `.symtab` hits). Do not port these as the Kepler sizing
  path; the live FBPA-mask consumer is still untraced.
- No immediates `0x11020c`, `0x10f20c`, `0x10020c`, `0x100200`, `0x10120c`
  appear in `.text` (`sym470.py`): Kepler sizing is not a Maxwell-style
  immediate CSTATUS read. Unclassified `0x20c`-offset cluster:
  `_nv029470rm` (≥11 sites), `_nv029425rm`, `_nv029763rm`, `_nv030460rm` —
  first decompile targets (Phase A1 of `PORT-PLAN.md`).
- Consequence: the GK107 physical-memory size comes from the generic FB query,
  not from any of the 470 per-chip helpers above. That generic query has not
  been traced yet, so `read_vram_bytes_for_family` still returns `None` for
  Kepler rather than guessing.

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

## Open items (require deeper REA before silicon claims)

Tracked as Phase A/B steps of [`PORT-PLAN.md`](PORT-PLAN.md):

- ACR support on GK107 (`AcrFalconTarget`), FECS/GPCCS signed firmware bundles (B4).
- Kepler devinit / PMU boot sequences (B5).
- Exact NVDEC/NVENC class IDs and copy-engine count for GK107 (B7/E).
- Time/`NV_PTIMER` BAR0 offsets for Kepler usermode doorbells (live `0x9400`
  reads a running timer, so `NV_PTIMER` is at the Maxwell offset).
- The GK107 generic FB physical-memory-size query (the `0x100ce0`/`0x1183a4`
  helpers are unimplemented on silicon), plus the per-FBPA `CSTATUS` stride and
  the Maxwell-MB conversion (A1: `_nv029470rm` cluster first).
- Correct GK107 `SEC2` Falcon base (`0x87100` is unimplemented; B3).
