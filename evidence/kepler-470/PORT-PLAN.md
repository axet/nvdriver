# GK107M port plan — bringing Kepler up in `nvidia_rs`

Status: **plan of record** (2026-12-07). Supersedes ad-hoc notes in
[`REA.md`](REA.md) §"Open items"; those findings stay as evidence.
Target: NVIDIA `nvidia_rs.ko` (clean-room Rust driver, 580.178.04 parity
baseline) on the real `GK107M` card (`10de:0fe9`, GT 750M Mac Edition,
`0000:01:00.0` on mbp113), REA-sourced from **470.256.02**
(`nv-kernel.o_binary`, sha256 `d6451862…b1de`).

The goal is *exact behavior*, not approximation: every register sequence,
struct layout, status code and error ordering ported from 470 must be
REA-verified before it is written, verified offline before it is run, and
verified on silicon step by step (repo 7-step loop, `AGENTS.md` §1).

---

## 1. What already exists (proven, in tree)

All uncommitted on the working tree; container builds pass
`cargo fmt/clippy/test`, `make modules`, `tools/check_kernel_module.py`.

| Piece | Where | State |
|---|---|---|
| `ArchFamily::Kepler` keyed on boot arch `0x0e` | `src/nvidia/src/gpu/chip_arch.rs` | done |
| `ChipId::Gk104/Gk1107/Gk107` (impl `0x04/0x06/0x07`), `MmuVersion::Kepler` | `chip_arch.rs`, `legacy_hal.rs` | identity only |
| `KEPLER_PROFILES` (3 entries) | `src/nvidia/src/gpu/legacy_hal_data.rs:225` | identity/class data from the 470 chip table |
| `KEPLER_PRODUCTS` (22 `GK107M` IDs) + `is_kepler_device()` | `src/nvidia/src/hardware.rs` | admission ahead of the 580 legacy blacklist |
| Dual probe gate: PCI ID **and** `(boot42 arch 0x0e, impl)` → `ArchFamily::Kepler` | `src/nvidia/kernel/gpu.rs:874` (`KernelGpu::prepare`) | done, admission test passes |
| `KEPLER_INVENTORY` read-only diagnostic | `src/nvidia/kernel/adapter_start.rs:231` | captured in live probes #1/#2 |
| First-open refusal `-EOPNOTSUPP` before any BAR0 write | `adapter_start.rs:2320` (`boot_maxwell_pascal_pre_gsp_inner`), `rmapi_engine.rs:3676/5238` (`activate_legacy`), `firmware_pack.rs:79` (`request_legacy`) | intentional; removed incrementally per phase below |

**Live probe #1** (`live-probe-1.log`, 2026-12-07) proved: insmod rc=0,
nouveau unbind/bind clean, device nodes created, one `open()` returns
errno 95 *before any write*, no hang, taint unchanged (`12801`), nouveau
rebound, display intact. The read-only register inventory is the silicon
baseline every later phase is checked against.

## 2. What REA has established so far (470.256.02)

All offsets are `.text`-relative vaddrs unless noted. Ghidra loads the same
object at `objdump_vaddr + 0x16110e0` (verified: `_nv022908rm` objdump
`0x44e3d0` ↔ Ghidra `0x1a5f4b0`).

- **Chip identity**: GK107 → chip-table entry (file off `0xadd920`, 113×12 B)
  → HAL index `0x11` = class 0, bit 17. Class-0 dispatch mask in both FB
  HAL constructors is `1<<bit & 0x1ffb8000 != 0` (bit 17 ∈ mask).
- **FB HAL constructor** `_nv003073rm` @ `0x884390` (27 916 B): for GK107
  (class-0 / bit-17) slot `0xdb8` ← `_nv030112rm` (empty `repz ret` no-op),
  slot `0x12e0` ← `_nv030599rm` @ `0x882940` and slot `0x12e8` ←
  `_nv030507rm` @ `0x882950`, both 6-byte `mov $0x56,%eax; ret`
  (`NV_ERR_NOT_SUPPORTED`) stubs. (An earlier revision recorded `0x12e8` as
  NULL; disassembly corrects that.) So neither `_nv030509rm` (`0x100ce0`) nor
  `_nv030508rm` (`0x1183a4`) — installed only on the class-1 path — runs for
  GK107, consistent with silicon: both registers read the unimplemented
  sentinel (`0xbadf1000`/`0xbadf1100`).
- **CSTATUS-summing family is not the sizing path (re-scoped 2026-12-08)**:
  the CSTATUS-summing family `_nv003072/74/75/76/79rm`, `_nv003116rm` @ `0x8b1f30`,
  `_nv003143rm` and their callee trees (`_nv029763rm`, `_nv029470/425rm`,
  `_nv030952rm`, `_nv022908/9rm`, `_nv025365rm`, `_nv023896rm`, `_nv024939rm`,
  `_nv025363/64rm`) were earlier reported "dead code, 0 in-edges,
  triple-confirmed" — that was an artifact of the pre-correction reference
  model. The corrected `gists/nv470_refgraph.py` shows the family is
  *referenced* and internally interconnected (`_nv003073rm` calls
  `_nv003074-077rm` through real PC32 relocs; the "Ghidra mislabels" claim
  is retracted too). Referenced ≠ executed on GK107 (chip guards decide
  that). The sizing conclusion is unchanged and rests on the immediate scan
  below (470 never reads `0x11020c`/`0x11120c`) plus probe #2. None of
  these may be ported as the Kepler sizing path.
- **No CSTATUS reads exist at all** (decisive): the immediates `0x10020c`,
  `0x10f20c`, `0x11020c`, `0x11120c` have **zero** references in `.text`,
  live or dead (`gists/kepler_live_size_readers.py` streams the full objdump and
  attributes each hit). Kepler FB sizing is not a Maxwell-style
  immediate-read sum (the 580 path `_nv043986rm`/`_nv043987rm` in
  `src/nvidia/src/mmu/vram.rs` does **not** carry over). The apparent
  "live `0x20c` readers" `_nv038610rm`/`_nv038609rm` are display/EDID
  functions (false positive: `0x20c` is a struct field, constants `0xed4`/
  `0x1a286` are display timings). The live `0x100ce0`/`0x100800` readers
  (`_nv031115rm`, `_nv030055rm`) only *configure* those registers, and the
  chip table (`0xadd920`, `{class, impl, 0}` rows) has no size field.
  **Conclusion: 470 has no register/table sizing path for GK107** — see
  [`REA.md`](REA.md) "Phase A1 resolution". The size must come from
  devinit/VBIOS (non-register) or the hardware-exposed `CSTATUS` (probe #1:
  `0x400`/partition). Decision point for Phase A below.
- **Silicon FB-size candidates** (probe #1 `[O]`): `0x10f20c` = `0x400`,
  `0x11020c` = `0x400`; PTOP block `0x22430..0x2245c` = `1,2,2,2,4,3,4,0…`
  (same offsets as the 580 Maxwell constants `MAXWELL_NUM_FBPS`/`NUM_FBPAS`
  in `vram.rs`); `0x22554` = 0; `0x100c00..0x100c1c` = `fff00000,
  11111311,11111111,11111111,00fecef0,badf1000,80800000,0`. The card is
  2 GiB, so a decode of `0x400` per FBPA × 2 FBPAs = 2 GiB is the expected
  outcome — but the 470 decode must be confirmed, not assumed.
- **Falcon control** (pre-boot, `[O]`): PMU `0x10a100` = `0x20`, FECS
  `0x409100` = `0x10`, GPCCS `0x41a100` = `0x10` — all implemented. SEC2
  `0x87100` = `0xbadf1100` — **wrong base for GK107**; the 470 code
  references `0x87000` in `_nv022998rm+0x18` and `_nv037334rm` (chip-gated
  selection still to be traced).
- **Classes present**: `0xa097` KEPLER_3D, `0xa0c0` KEPLER_COMPUTE_A,
  `0xa06f` GPFIFO_A, `0xa06c` CHANNEL_GROUP_A, `0xa0b5` DMA_COPY_A,
  `0xa140` INLINE_TO_MEMORY_B; display is EVO `v02_01` (base `0x917d`
  core class), not NVDisplay.
- **Toolchain**: local pyghidra works
  (`GHIDRA_INSTALL_DIR=/workspace/.rea/ghidra-root/usr/share/ghidra`,
  `JAVA_HOME=/workspace/.rea/jdk25/usr/lib/jvm/java-25-openjdk-amd64`,
  `.rea/venv/bin/python`); helpers `.rea/batch_decomp.py` (multi-function
  decompile → `/tmp/opencode/decomp/`), `.rea/xrefs.py` (needs analysis;
  project opened with `analyze=False` has no xref tables),
  `.rea/sym470.py` (objdump immediate/callee mapper). The ghidra MCP
  server is down (ECONNREFUSED); retry opportunistically, pyghidra is the
  fallback. Shared Ghidra project stays read-only.

## 3. Method (binding for every phase)

1. **REA first**: decompile/disassemble the exact 470 functions and their
   callees; record struct offsets, bitmasks, error ordering, register
   sequences in `REA.md` with `[A]/[D]/[E]` tags; silicon readings get `[O]`.
2. **Implement faithfully** in the existing legacy-HAL structure
   (`mmu_v1`, `pre_gsp_boot`, `fifo` reuse with Kepler parameters — the
   decision of 2026-12-07), no placeholder stubs, no guessed constants.
3. **Offline first**: unit/oracle tests using the probe-#1 register values
   and synthetic 470 traces; `tools/check_*` where applicable. Nothing
   touches silicon before this passes.
4. **Live, incrementally**: each unlocked subsystem gets its own mbp113
   probe round via `gists/kepler_live_probe.sh` (detached, `EXIT`-trap
   cleanup, `hung_task_timeout_secs=120` + `hung_task_panic=1` +
   `panic=30` + `panic_on_oops=1` safety net, restore on exit), one GPU,
   bring-up levels via the `bringup=` module param, baseline read-only
   inventory before/after. A timeout is a stop signal, never a retry.
5. **Docs as you go**: `REA.md` (findings), `README.md` +
   `docs/PARITY_AND_UNLOCKS.md` (status per unlocked subsystem), evidence
   logs per probe round.

Repo gates (must stay green between phases): `cargo fmt --all --check`,
`cargo clippy --workspace --all-targets -- -D warnings`,
`cargo test --workspace`, `make modules`,
`tools/check_kernel_module.py` (+ `tests/kernel-module-gate`).
`tools/validate_all.sh` cannot fully run in this container (host-specific
scripts); run the runnable subset per phase and the full 36/36 on a host
where it applies before any merge discussion.

Machine safety (`AGENTS.md` §2) applies to geodd03; mbp113 follows the same
rules: never sysfs-reset the GPU, never trace the stock driver, reboots are
the user's decision, keep one root shell open during probes.

---

## Phase A — FB geometry and VRAM sizing (first unlock)

**Goal**: `read_vram_bytes_for_family(Kepler, …)` returns the true size
(`2 GiB` expected) from a 470-verified algorithm; offline-tested against
probe-#1 values. No register writes yet.

- **A1. Find the 470 sizing path** (REA) — **search complete 2026-12-07,
  negative result**: 470.256.02 has **no live register/table sizing path for
  GK107**. Eliminated (full evidence + addresses in [`REA.md`](REA.md)
  "Phase A1 resolution"): the FB-HAL size slots are `0x56` stubs
  (`_nv030599rm`/`_nv030507rm`); the CSTATUS-summing family is dead (0
  in-edges); the absolute CSTATUS offsets have zero references; the live
  `0x100ce0`/`0x100800` readers only configure; the "live `0x20c`" pair is
  display/EDID; the chip table has no size field. 470's size must come from
  devinit/VBIOS (non-register) or from the hardware-exposed `CSTATUS`.
  **Resolution (2026-12-08, user-directed)**: rather than choosing a
  mechanism a priori, *every* candidate register path was dumped on silicon
  and the hardware picked. Probe #2 (strided `+0x20c` sweep across the whole
  PFB aperture + FBPA1 window + `0x100800`) measured the winning path:
  `Σ CSTATUS(((0x110+i)<<12)+0x20c) & 0x1ffff` MiB over `PTOP 0x2243c`
  (NUM_FBPAS=2) partitions = 2 × 0x400 MiB = **2 GiB = the card's physical
  size**. Every other candidate is unimplemented or not a size (`0x10020c`,
  `0x100ce0`, `0x1183a4`, `0x21c14` all `0xbad…`; `0x100800` is a config
  word). The enable source is the PTOP topology count itself (GK107 has no
  fuse block); the Maxwell FBPA stride formula is confirmed on GK107
  silicon. Evidence: [`REA.md`](REA.md) "Live probe #2",
  [`live-probe-2.log`](live-probe-2.log). This is the hardware-verified
  `CSTATUS` arm: it matches 470's *effective* size, not a 470 register
  sequence — recorded as the divergence, honestly.
- **A2. Implement** `ArchFamily::Kepler` arm in
  `src/nvidia/src/mmu/vram.rs` mirroring the verified algorithm (same
  `valid`/`VRAM_BYTES_PLAUSIBLE` gating as other families; `0xbad…`
  sentinels rejected). — done 2026-12-08 (`read_kepler_fb_bytes`).
- **A3. Offline tests**: unit test fed with the probe-#1/#2 inventory values
  (expect 2 GiB); negative tests (`0xbadf…`, zero, all-ones, implausible
  sum) must return `None`. Add the live values to the oracle fixture set.
  — done 2026-12-08.
- **A4. Live probe #3** (read-only): enable sizing in the prepare path but
  keep the first-open refusal; verify the computed size is logged and
  equals 2 GiB on silicon. Exit: probe-#3 log in `evidence/kepler-470/`.
  (Probe #2 already dumped every input the arm reads; probe #3 verifies the
  *computed* result end-to-end.) — done 2026-12-08. The sizing arm runs on
  the Kepler first-open refusal path (gated on `hardware_inventory`, so a
  production open stays a pure refusal) and logged `0x80000000`/`0x0`
  (bring-up notes `0x4c470009`/`0x4c47000a`) = **2 GiB** on the real card;
  the open still returned errno 95 and cleanup was clean. Evidence:
  [`REA.md`](REA.md) "Live probe #3",
  [`live-probe-3.log`](live-probe-3.log),
  [`gists/kepler_live_probe3.sh`](../../gists/kepler_live_probe3.sh).
  **Phase A complete.**

## Phase B — Boot HAL port (pre-GSP, in 470 order)

Each subsystem below is its own REA → implement → offline-test → live-verify
cycle; the `-EOPNOTSUPP` refusals
(`adapter_start.rs:2320`, `rmapi_engine.rs:3676/5238`,
`firmware_pack.rs:79`) are removed **only** when the whole chain for that
subsystem is ported and offline-tested. Order follows the 470 boot graph,
not convenience:

- **B1. PMC init**: clocks/strap/intr masks/boot scratch; REA the 470 PMC
  init entry (find via `_nv003073rm`-sibling constructors and the device
  construct path); live-check `0x200` PMC_ENABLE semantics.
  *Progress 2026-12-08:* the dedicated PMC/INTR HAL cluster (`_nv003108/3109rm`)
  is *referenced* (one PC32 in-edge each via `_nv002877rm` ← `_nv003585rm`;
  the earlier "DEAD in 470" verdict was a reference-model artifact —
  `REA.md` B1.1) and not executed on the GK107 path; all live PMC access is
  thunk-idiom (vtable dispatch), no direct BAR0 writes. The slot-0x13d8 tree (`_nv003093rm`) installs per-chip
  interrupt-setup handlers, **but GK107 (w10=0x11, w14=14) installs none of them**
  (rigorous guard enumeration — `REA.md` B1.3). Chipinfo words now fully mapped
  (`_nv002949rm`/`_nv003185rm`/`_nv003188rm`). Boot chain mapped
  `rm_init_adapter`→`_nv000712rm`→`_nv000711rm`→`_nv011947rm`; `_nv000712rm` is
  memory-region setup (NOT PMC init) and `_nv011947rm` is a **read-only** PMC
  discovery orchestrator (pure vtable dispatch). `func_0x0206d600` resolved as a
  Ghidra artifact (indirect `__x86_indirect_thunk_rax` dispatch). The 0x143xxxx
  "HAL table" is a record table via accessor stubs (`_nv003439rm` is a record
  walker); ctor lineage corrected (`_nv003273rm`→`_nv003545rm`). *Progress
  2026-12-08 part 2:* the class-0xc discovery machinery is fully decoded —
  `_nv036038rm` (translate+verify, 11-class candidate order), `_nv009752rm`
  (static `offset × class → sub-offset` table, 9×48 B, dumped),
  `_nv039410rm` (per-class availability bitmap) — and `_nv011947rm`'s probe
  loop is confirmed to fill `+0x2814`/`+0x2838` in place (no separate cache
  filler). The real MMIO path is the bounds-checked primitive family
  `_nv033143..148rm` with `{base,size}` window descriptors. For GK107 this
  cluster is **read-only**; strap decoding (`_nv030314/15rm`) is installed
  only when runtime `w12 != 0`. Remaining B1: whether any GK107 path writes
  `0x200`/`0x140`/`0x144` at all. See `REA.md` B1.1–B1.10.
  *B1 conclusion 2026-12-08:* **no such write exists in the adapter-init path.**
  All 18 wr32 primitive call sites use engine windows, never PMC offsets; all
  `_nv036038rm` callers are query/config paths; GK107's PMC-ish HAL slots are
  stubs; the only `0x200` reference is a `_nv039410rm` availability query. The
  four fnptr-table write bundles remain unclassified and are the B7 target for
  the INTR_ENABLE writer. B1 is therefore a **verify-only** step (read + log
  `PMC_ENABLE`, preserve it, leave the zeroed interrupt pair alone), not a
  write sequence; probe #4 confirmed `0x140`/`0x144` are zero on silicon before
  our first BAR0 touch. See `REA.md` B1.11 and "Live probe #4".
- **B2. PFB/FB init**: FBPA enable (Phase A result), per-FBPA init
  sequence, memory size publish, MC/BB config. This is the largest and
  riskiest phase — every write sequence REA'd from the exact 470 handler,
  including error ordering and the assert paths (`_nv032177rm`-style
  `0xe1a5f3a`-class error codes seen in the mask helpers).
  *B2 conclusion 2026-12-08:* **there is no GK107 FBPA/MC/BB write to
  port.** The full device/FB HAL table was recovered by emulating
  `_nv003073rm` (591 slots; `gists/kepler_hal_slots.py`,
  `evidence/kepler-470/hal-slots-*.txt`), and the direct-call closure from
  every installed slot (925 functions, depth 7) contains **zero** function
  with an immediate in the FBPA/MC aperture `[0x110000,0x120000)` — the
  `0x11c100` hits are a chip-class bitmap. Only six slots write a constant
  PFB register, all MMU/L2 plumbing in `0x100xxx` (`0x100c10` sysmem flush
  buffer, `0x100cac`/`0x100cb0` MMU atomic cap, `0x100800`, `0x1007xx`,
  `0x100d74`) and therefore Phase C / existing-Maxwell work, not B2.
  FBPA training/enable and memory configuration are inherited from VBIOS
  devinit (probes #1–#3 already read a valid 2 GiB CSTATUS sum and a
  programmed `PMC_ENABLE`). The FBPA writes that do exist are outside B2: the
  **ClockManager** HAL table (`_nv003049rm`, 105 slots, class magic
  `0xbcadd3`) replays FBPA *timing* values (`_nv015283rm`) as part of clock
  programming — the rest of that table is PLL registers in
  `0x137xxx`/`0x132xxx` — and a separate control-path class
  (`_nv003122rm`-installed `_nv009926rm`/`_nv009927rm`/`_nv009928rm`) writes
  the FBPA address pairs `0x110040`/`0x110044` and `0x1103c0`/`0x1103c4`.
  Neither is FB init; both move to their own phases (clock/perf, and the
  class that owns that control path). B2 is **verify-only**, like B1; the
  only remaining question (does 470 re-run devinit on Kepler?) is B5 (PMU).
  Evidence: `REA.md` B2.1–B2.5, `gists/kepler_hal_pfb_census.py`,
  `evidence/kepler-470/hal-slots-gk107-pfb-census.txt`.
  Next: **B3 — SEC2** (fold the B2 verify reads into the first SEC2 probe).
- **B3. SEC2**: **closed as verify-only (2026-12-08).** SEC2 is not
  instantiated on GK107: GK107's engine-table getter is `_nv020449rm` (8 rows
  selected by chipinfo `w10 = 0x11`), which has no `0x28c40800` row; silicon's
  `NV_PTOP_DEVICE_INFO` enumerates exactly those 8 device types and no SEC2;
  and the SEC2 window `0x87000` reads `0xbadf1100` (six independent reads).
  470 registers the SEC2 HAL ctor but never constructs the object, and all
  SEC2/ACR paths sit behind the presence predicate (bit 38). No SEC2 boot
  sequence is ported; Kepler GR firmware is the host-pushed FECS/GPCCS load
  of B4, and the Kepler firmware pack stays a refusal. Read-only BAR0 access
  (`gists/kepler_bar0_read.py`, no unbind) is the preferred probe method from
  now on. Evidence: `REA.md` §B3, `device-info-gk107.txt`, `bar0-b3.txt`.
- **B4. FECS/GPCCS**: REA closed for the GK107 path (`REA.md` B4.1–B4.7).
  GK107 loads FECS/GPCCS via the host-push **unsigned** protocol:
  `_nv020000rm` at slot 0x238 (installed by `_nv003104rm` behind a chip
  guard; slots 0x1f0/0x1f8 not installed), triggered by runtime RM control
  calls (`_nv04015x`/`_nv040160` family, 5-key dispatch table), with the
  segment arrays pre-filled into the target object (`+0x440..0x464`). ACR:
  resolved by B3 — GK107 has no ACR/SEC2, so the Kepler `None` in
  `legacy_hal.rs` is correct (rationale comment upgraded from "not yet
  REA-ported"). No signed-FW bundle machinery exists in the GK107 path.
  Open (B4.7): the segment-array producer, who issues the control calls,
  and the 41-byte blob at `.rodata+0x13e1be0` (slot-0x6f0 getter
  `_nv022936rm`, which **does** fire on GK107 — earlier "does not fire"
  note was a bit-arithmetic error).
- **B5. PMU/devinit**: `0x10a100` implemented; REA the Kepler PMU boot and
  devinit sequence (470 names TBD), including any PMU firmware load.
- **B6. GR**: context init, SW notify, runlist for `0xa097`/`0xa06f`/
  `0xa06c`; REA the 470 GR init and channel-group setup.
- **B7. FIFO/DMA/copy**: `0xa0b5` DMA copy, `0xa140` inline-to-memory;
  engine count and class assignment (open item in `REA.md`).
- **Firmware packs**: `LoadedPack::request_legacy` currently refuses
  Kepler (`firmware_pack.rs:79`); the Kepler pack name is a reserved
  identifier. B4 shows GK107 GR firmware is host-pushed unsigned segments
  (`_nv020000rm`), with no signed-bundle machinery in the path — the refusal
  stays until the B4.7 open items (segment producer, control-call trigger,
  41-byte blob) are resolved and 470 says a pack is needed.

Live verification per subsystem: extend `KEPLER_INVENTORY` with the
subsystem's post-state registers, run probe rounds with `bringup=` levels,
compare against the 470-derived expectations; any divergence → REA the
failing handler and its caller before patching (root cause, never symptom).

## Phase B9 — real scanout on Kepler EVO (2026-12-09 plan)

B8 stops at `card0` + `fb0` + fbcon with the virtual DP connector: fbcon
renders into our fbdev buffer, but `kms_hw_commit_head` returns before
touching any display register and no Kepler SOR/head is programmed. B9 makes
the GPU scan out that buffer on a physical output.

Plan of record: `evidence/kepler-470/B9-PLAN.md`. Summary:

1. **B9.0** safe live snapshot: `card0-eDP-1` EDID + modes and a read-only
   BAR0 dump of the Kepler EVO blocks (`0x610000`, `0x616000`, `0x61c000`,
   `0x640000`, `0x660xxx`) with nouveau bound. No writes.
2. **B9.0b** one unbind, no module: capture the same registers right after
   nouveau unbinds, then rebind. Answers whether the head keeps scanning
   (warm-handoff path) or the engine is shut down (full cold init needed).
3. **B9.1** 470 REA for the pre-NVDisplay EVO path: channel method tables and
   pushbuffer submission, head/window/immediate programming, SOR + DP/eDP
   link training + DPCD/AUX, VPLL, panel power sequencing, backlight, DCB →
   connector → SOR/head mapping, EDID read. **Channel/head/base method map,
   RAMHT/ctxdma mechanism and the B1 restore sequence are done** (`REA.md`
   §B9.1, 2026-12-09); DPCD/AUX, panel power and backlight sequencing remain
   for B2.
4. **B9.2** offline implementation (`display_evo.rs`, pre-NVDisplay commit
   path in `nvidia_rs_modeset`, DCB/EDID wiring), unit + Unicorn oracles,
   full offline gate.
5. **B9.3** silicon: test pattern, register readback, head CRC and/or
   user-visible confirmation, automatic rollback; stop and REA any
   divergence.
6. **B9.4** modes/fbcon at the real mode, DPMS/blank, backlight.
7. **B9.5** external outputs if DCB has them, then teardown/restore parity.

Candidate paths are tried in order of cost and evidence, not preselected:
warm handoff (reuse nouveau's trained SOR/link, change only the surface
address), external output first if DCB shows one, then full cold init from
an unbound GPU. Every path must end with a clean nouveau restore.

## Phase C — MMU and UVM

- REA the 470 Kepler MMU format (page-table layout, invalidation/purge
  sequences) and confirm or refute the current `MmuVersion::Kepler = 0`
  placeholder and the "reuse `mmu_v1`" assumption (`legacy_hal.rs:218`).
- Port the format behind the existing MMU HAL; offline-test against 470
  traces (`tools/mock_gv100_diff.py`-style oracles where applicable).
- UVM ioctls: parity-test open/map/unmap against recorded 470 behavior
  once Phase B gives a working RM.

## Phase D — Live unlock and CUDA smoke (mbp113)

1. Probe rounds per Phase B subsystem (one GPU, safety net, baseline
   before/after, `EXIT`-trap cleanup, nouveau rebound afterwards).
2. Once RM ioctls answer: `nvidia-smi`-equivalent device query through our
   rmapi node, then CUDA smoke (device query, alloc/free, H2D/D2H/D2D,
   kernel launch) if/when userspace can talk to `nvidia_rs` on mbp113.
3. Every transcript and register dump saved under `evidence/kepler-470/`
   with `[O]` tags; `REA.md` updated with divergences and fixes.
4. Stop conditions: any hang → report to user, hand over
   `tools/emergency_reboot.sh --confirm` procedure (do not run it
   unasked); any `D`-state task or new taint bit → stop GPU work, health
   check first.

## Phase E — Stretch (explicitly out of near-term scope)

- Display/KMS/Wayland on Kepler: needs boot HAL + EVO display classes
  (`v02_01`, `0x917d` family) + KMS + userspace. Panel stays on nouveau;
  not attempted until Phases A–D are done and the user wants it.
- GK104/GK106/GK108 bring-up: identity is admitted; boot HAL is
  GK107-first, then re-validated per chip via the same gates.
- NVDEC/NVENC class assignment confirmation (open item in `REA.md`).

## Risks and known traps

- **Sentinel semantics**: `0xbadf1000`/`0xbad0011f`/`0xbadf1100` are
  "register not implemented", never data. Any ported algorithm must reject
  them (the `valid`/`0xbad` filters in `vram.rs` are the pattern).
- **Referenced ≠ executed**: the earlier "dead code" findings
  (`_nv003116rm`/`_nv022908/9`, `_nv003108/3109rm`) were reference-model
  artifacts — the corrected `gists/nv470_refgraph.py` shows those families
  are referenced via 32S immediate-field stores and section-relative calls.
  Never port a function just because it looks relevant, and never declare
  one dead because a naive scan says so: confirm a live reference chain
  first, then the chip guards that decide GK107 execution.
- **580 bias**: anything sourced from the 580 binary (e.g. the Maxwell
  CSTATUS-sum constants) must be re-verified against 470 for Kepler; the
  repo's `MAXWELL_FBPA_CSTATUS = 0x11020c` convention is *not* evidence
  for Kepler until 470 says so.
- **Object-file artifacts**: relocation offsets in `readelf -rW` are
  section vaddrs; calls/stores of local functions appear as
  `R_X86_64_32S` on immediate fields inside `.text` (e.g.
  `movq $imm32, 0x4d0(%rdi)`) — those stores ARE the slot installs. The
  reference model must handle: (a) PC32 call targets = `S+A+4` (named-symbol
  addend `-4`), (b) 32S/64 data stores = `S+A`, (c) section-relative targets
  (`.text + target-4`), which `readelf` prints with an empty symbol name.
  The pre-correction model missed (b)+(c) and produced spurious "dead code"
  verdicts. objdump's printed call/jmp targets are fall-through and must not
  be trusted for call edges; the reloc dump (`.rea/tmp/rel470_full.txt`) is
  authoritative. Ghidra decompile function boundaries are unreliable in this
  object too (`REA.md` B4.6).
- **Hardware safety**: no sysfs reset/remove, no `setpci` bridge resets, no
  mmiotrace of the stock driver, no rebind back to stock `nvidia.ko` after
  `nvidia_rs`/`vfio-pci` touched a GPU, reboots are the user's call.
- **Never unbind nouveau with a live graphical session**: `isolate
  multi-user.target` reporting `inactive` is not enough — `gnome-shell` can
  survive for seconds and tearing the DRM device down under it oopses the
  kernel. Probe scripts must hard-stop if any `gnome-shell`/`Xwayland`/`mutter`
  process remains (`reports/incident-2026-12-08-mbp113-probe6-reboot.md`).
- **Prefer read-only BAR0 access** (`gists/kepler_bar0_read.py`): mmap
  `resource0` read-only and pread the offsets; no unbind, no module, desktop
  untouched. Probe #6/B3 showed the values match the driver-read inventory
  bit-for-bit, so register questions that need no writes no longer require a
  bind/unbind round.

## Progress log

- 2026-12-07: identity plumbing + probe #1 done (this plan written).
  Phase A started: FB HAL slot extraction, `_nv029470rm` cluster and the
  dead-code finding recorded in §2.
- 2026-12-07 (later): **A1 search complete — negative result.** Corrected
  liveness model (`gists/kepler_liveness.py`, name-keyed; 16095/38815 reachable)
  triple-confirmed the CSTATUS-summing family dead; `gists/kepler_live_size_readers.py`
  proved zero references to all absolute CSTATUS offsets. FB-HAL size slots
  corrected to `0x56` stubs (`_nv030599rm`/`_nv030507rm`, not NULL); the
  "live `0x20c`" lead (`_nv038610rm`/`_nv038609rm`) is display/EDID; chip
  table has no size field. 470 has no register/table GK107 sizing path —
  size is devinit/VBIOS-published or hardware-`CSTATUS`. Decision point
  (a)/(b) recorded in Phase A1; awaiting direction before A2.
- 2026-12-08: **A1 resolved empirically — probe #2 measured the sizing path.**
  Per user direction ("try all paths… not choice one"), the inventory grew a
  strided `+0x20c` sweep over the whole PFB aperture (`0x10020c..0x11f20c`),
  the FBPA1 window and `0x100800`; probe #2 ran clean on mbp113 (6 s, no
  hang, taint unchanged, nouveau rebound). Result: FBPA0/FBPA1 CSTATUS both
  `0x400` MiB, FBPA2 unimplemented, FBP-level `0x10020c` unimplemented,
  `0x100800` a config word — the PTOP-counted per-FBPA CSTATUS sum is the
  only path reproducing the physical 2 GiB. A2 (`read_kepler_fb_bytes`) +
  A3 (offline tests fed with the live values) implemented; next is A4
  (live-verify the computed size). Evidence: `REA.md` "Live probe #2",
  `live-probe-2.log`, `gists/kepler_live_probe2.sh`.
- 2026-12-08 (later): **A4 done — probe #3 verified the sizing arm
  end-to-end; Phase A complete.** The Kepler arm now runs on the first-open
  refusal path (gated on `hardware_inventory`, best-effort so the `-95`
  refusal errno is never altered) and logged `0x80000000`/`0x0` via bring-up
  notes `0x4c470009`/`0x4c47000a` = 2 GiB on the real GK107M; open still
  errno 95, inventory re-read the identical size words, cleanup clean
  (nouveau rebound, taint 12801 baseline, no D-state). Volatile status words
  drifted again (`0x110210`/`0x111210`) while the `CSTATUS` size words stayed
  `0x400` across all three probes. Evidence: `REA.md` "Live probe #3",
  `live-probe-3.log`, `gists/kepler_live_probe3.sh`. Next: Phase B (boot HAL
  port — SEC2 base, PMU/FECS/GPCCS, devinit), removing `-EOPNOTSUPP`
  incrementally per subsystem.
- 2026-12-08 (B1): **B1 boot path fully mapped and closed as a verify-only
  step.** `rm_init_adapter`→`_nv000712rm`→`_nv000711rm`→`_nv011947rm` is a
  read-only PMC *discovery* path (class-0xc translator `_nv036038rm`, static
  capability table `_nv009752rm`, per-class availability `_nv039410rm`); the
  bounds-checked MMIO primitive family `_nv033143..148rm` is the real register
  path; the dedicated PMC/INTR HAL cluster and the HAL record-table accessor
  lead are dead. All 18 wr32 call sites use engine windows, never
  `0x200`/`0x140`/`0x144`; GK107's PMC-ish HAL slots are stubs. Probe #4
  recorded `PMC_ENABLE = 0xfc37b1ff` (same as probe #3) and
  `PMC_INTR_EN_0/1 = 0`, so devinit leaves interrupts disarmed and B1 must not
  write either register. The four fnptr-table write bundles
  (`_nv016974rm`/`_nv009823rm`/`_nv011262rm`/`_nv009946rm`) are the B7 target
  for the eventual INTR_ENABLE writer. Evidence: `REA.md` B1.1–B1.11,
  "Live probe #4", `live-probe-4.log`, `gists/kepler_live_probe4.sh`.
  Next: **B2 — PFB/FB init.**
- 2026-12-08 (validation environment): the workspace was migrated to a
  `7.3.4+deb13-amd64` host whose `/boot` is not mounted, so the old
  `validate_all.sh` guest path broke. Restored the intended layout instead of
  weakening checks: installed `kmod`/`busybox`/`cpio`/`sudo`/`qemu-system-x86`,
  placed the matching `linux-binary-7.3.4+deb13-amd64` (trixie-backports)
  `vmlinuz` at `/usr/lib/modules/7.3.4+deb13-amd64/vmlinuz`, exposed the
  header tree at `/lib/modules/$(uname -r)/build`, removed the container's
  default ACL on `/tmp` (it made every fresh directory `0777`, which the
  firmware-install root-controlled-path checks correctly reject), and mapped
  `/dev/console` into the initramfs staging tree by bind mount because the
  container lacks `CAP_MKNOD`. `tools/validate_all.sh --offline` now reports
  no failures (3 optional steps SKIP: stock-580 parity binaries, GSP-620
  headers, GP106 oracles); guest EDU tests pass in QEMU/KVM.
- 2026-12-08 (rebase): **branch rebased onto `origin/master`** (182 upstream
  commits, base `cf955f97` → `793ed464`), before starting B2, because upstream
  changed exactly the files B2 will touch (`adapter_start.rs`,
  `legacy_hal.rs`, `vram.rs`, `hardware.rs`, kernel shims, `Makefile`). The 14
  Kepler commits replay cleanly; content conflicts were confined to Kepler's
  own doc rows (`README.md`, `docs/PARITY_AND_UNLOCKS.md`, `diagnostic.c`,
  `hardware.rs`) and to the regenerated
  `reports/kernel-module-codegen-validation.json`, which was taken from
  upstream and refreshed later. The two report-only commits were dropped and
  replaced by one regeneration on the rebased tree. Upstream's new
  `stable_indexes_preserve_all_original_admission_and_product_precedence`
  test mirrors `product()`/`pci_admitted()` over all 16-bit device IDs and had
  to learn the Kepler extension (commit `4ee3159f`). `validate_all.sh
  --offline` is green (2085 tests, 0 failed; same 3 optional SKIPs + `live`),
  and probe #5 re-ran the B1 baseline on the rebased module with bit-identical
  results. Evidence: `REA.md` "Live probe #5", `live-probe-5.log`.
  Next: **B2 — PFB/FB init.**
- 2026-12-08 (B2 closure): B2 was expected to be the largest write-porting
  phase, but the 470 GK107 HAL turns out to have **no FBPA/MC/BB write at
  all**. The device/FB HAL table (`_nv002850rm` → `_nv003073rm`, plus
  sub-constructors `_nv003074..77rm`) was dumped by Unicorn emulation for
  GK107 (`w12` 0/1/2), GM107 and GP107 (591 slots each; 20/60/24/22
  chip-sensitive differences; slot `+0xdb8` reproduces B1.11's hand REA
  exactly). A direct-call closure over all installed slots (925 functions,
  depth 7) intersects the set of functions with an `[0x110000,0x120000)`
  immediate in **zero** places; `0x11c100` is a chip-class bitmap, not an
  address. Six slots write a constant PFB register and all are MMU/L2
  plumbing in `0x100xxx` (`_nv030584rm` `0x100c10` sysmem flush buffer,
  `_nv031087rm` `0x100cac`/`0x100cb0` atomic cap after polling `0x100c80`,
  `_nv030298rm`/`_nv030970rm` `0x1007xx`, `_nv030964rm` `0x100800`,
  `_nv030723rm` `0x100d74`, `_nv030788rm` `0x100c34`), i.e. Phase C work.
  `_nv031129rm` is a generic per-partition write service with no init caller.
  FBPA enable/training, MC config and geometry are inherited from VBIOS
  devinit. Two caveats found afterwards and resolved: (a) `_nv015283rm`
  writes `0x110000 | idx | desc->+0x10` (bounds-checked table replay) and is
  installed at slot 0x848 of the 105-slot **ClockManager** table
  `_nv003049rm` (class descriptor `_nv001709rm` = `{0x2340, 0xbcadd3}`;
  `0xbcadd3` is the ClockManager magic in the 580 first-open spine, and the
  table's immediates are dominated by `0x137xxx`/`0x132xxx` PLLs) — clock-domain
  FBPA timing, so it moves to the clock/perf phase; (b) `_nv009926rm`/
  `_nv009927rm`/`_nv009928rm` write the FBPA address pairs `0x110040`/`0x110044`
  and `0x1103c0`/`0x1103c4` from a translated address table, installed by
  `_nv003122rm` and reached only from `_nv02572x`/`_nv02574x` — a control path,
  not FB init. B2 is therefore **verify-only**, and no extra silicon round is
  needed to establish it; the B2 state reads (`0x100c80`, `0x100cac`/`cb0`,
  `0x100c10`, `0x100800`) fold into the first B3 SEC2 probe. Remaining
  devinit-trigger question moved to B5 (PMU). Evidence: `REA.md` B2.1–B2.5,
  `gists/kepler_hal_slots.py`, `gists/kepler_hal_pfb_census.py`,
  `gists/kepler_clockmanager_class.py`, `evidence/kepler-470/hal-slots-*.txt`,
  `evidence/kepler-470/clockmanager-class-proof.txt`.
  Next: **B3 — SEC2.**
- 2026-12-08 (B3): **B3 closed as verify-only — SEC2 is not instantiated on
  GK107.** The engine-list getter for `w10 = 0x11` is `_nv020449rm` (8 rows at
  .data `0xa91300`), not the 17-row `_nv020452rm`; its flags column is exactly
  the PTOP device-type set read from silicon ({0,1,2,3,8,9,10,11} → GRAPHICS,
  CE0, CE1, CE2, 0x718b3d00, 0x40446900, NVDEC, NVENC), and it contains no
  `0x28c40800` row, so no SEC2 engine object is constructed and every
  SEC2/ACR path (all gated on presence bit 38) stays unreachable. Silicon: the
  `NV_PTOP_DEVICE_INFO` enumeration matches those 8 rows exactly, and the
  SEC2 window `0x87000` (the `{base,class}` table's SEC2 base for this family)
  reads `0xbadf1100` for the sixth time, with no falcon in
  `0x84100..0x8a100` at that offset. Kepler GR firmware is therefore the
  host-pushed FECS/GPCCS load (B4); the Kepler firmware pack remains a refusal.
  The reads were taken with the new read-only userspace BAR0 path
  (`gists/kepler_bar0_read.py`) — no unbind, no module, desktop untouched.
  Also recorded: the earlier `_nv020452rm` attribution for GK107 was wrong
  (fixed in `REA.md` §B3.2), and the `_nv000597rm` writer is `_nv040615rm`
  (allocates `0x22240` and stores at 0x7421df; filled by `_nv027657rm`).
  Probe #6 (the bind/unbind variant) aborted badly first: it unbound nouveau
  while `gnome-shell` was still exiting, the kernel oopsed and the machine
  rebooted; `reports/incident-2026-12-08-mbp113-probe6-reboot.md` has the
  timeline and the hard gate now in the script.
- 2026-12-08 (B4 REA): **B4 REA closed for the GK107 path** — the falcon
  loader is `_nv020000rm` (slot `0x238`, host-push unsigned IMEM/DMEM segments
  via the `0x1c80` window), the load trigger is runtime RM control calls (not
  adapter init) against pre-filled `A->0x1b0 +0x440..0x464` segments, ACR is
  resolved by B3 (no SEC2 on GK107), and the pre-correction "dead code" /
  "not firing" claims (CSTATUS family, PMC cluster, `0x6f0` store) are
  retracted in `REA.md` B4.5 — the reference model now uses the full reloc
  dump (PC32 = S+A+4, 32S/64 = S+A, section-relative targets). Tooling:
  `gists/nv470_refgraph.py` (reference/call graph) and the corrected
  emulator scripts. Open (B4.7): segment producer, control-call dispatch
  readers, the 41-zero-byte blob at `.rodata+0x13e1be0`. No code change: the
  Kepler firmware pack refusal stays until B4.7 resolves.
- 2026-12-09 (display bring-up, first slice): **GK107 display profile and
  class admission landed.** REA closed the display selector (`_nv000756rm`,
  `0x917d` cap bit `0x40`), the class→ordinal table (`_nv028841rm`, tag column
  is table `+4`, addend `0x13589c4`), the stride-12 registration table
  (`0x9170/0x9171/0x917a..0x917e` entries), the stride-`0x38` descriptor
  table (`{class@+0x10, flag@+0x20, kind@+0x34}`), and the EVO numbering
  (`_nv028822rm`: CursorImm `+0x11`, OverlayImm `+0x0d`, Base `+1`, Overlay
  `+5`, Core `0`; it matches `evo_v0205`, correcting the earlier "v02_01"
  label). Code: `arch_family_from_boot0` maps `0x0e0..=0x0ef` to Kepler;
  `for_chip(Kepler, 7)` supplies `0x9170/0x9171/0x917d/0x927c`, 4 heads,
  4 SORs, 0 compose windows; `is_display_rm_class` admits `0x9170/0x9171`;
  `DispChannelClass::from_rm_class` admits `0x917c` (Base) and `0x917d` (Core)
  so the KMS core/window allocations resolve. GB104/GK106 and GK110-class stay
  refused. The internal panel is confirmed on the dGPU (`card0-eDP-1`,
  2880x1800, enabled) and nouveau exposes four CRTCs, so the target is real
  scanout, not a phantom. Blocker for live probes was the missing SSH key;
  re-provisioned at `/workspace/ssh/key` (copy to a `0600` temp before use).
- 2026-12-08 (validation environment, regression): the guest step failed with
  "invalid module format" because `/usr/lib/modules/7.3.4+deb13-amd64/vmlinuz`
  had been replaced (mtime preserved at the 11:00 restore time, contents an
  unrelated Ubuntu `5.15.0-202-generic` image) after the B3 commit ran green
  with the real image. `pahole` was also missing (BTF step failed; module
  itself linked). Recovery: `apt-get install pahole`; add
  `deb http://deb.debian.org/debian trixie-backports main`, then
  `apt-get download linux-binary-7.3.4+deb13-amd64` and
  `dpkg-deb -x` → `/usr/lib/modules/7.3.4+deb13-amd64/vmlinuz` (sha256
  `954e792b6f37…`, byte-identical to the image recorded in the passing
  `reports/vm-adapter-*.json`). `validate_all.sh --offline` is green again
  (2085 passed, 0 failed, both EDU guests pass).
- 2026-12-09 (display bring-up, milestone): **GK107M reaches `card0` +
  `fb0` + fbcon, with the DRM/vblank path clean.** The stack is unbound from
  nouveau, `nvidia_rs.ko` (sha256 `8f0d5a19…`, `runtime_engines=0`) +
  `nvidia_rs_modeset.ko` (`fc611d3c…`) + `nvidia_rs_drm.ko` (`33db4d38…`,
  `modeset=1 fbdev=1`) load, and the attach probe reads the display fuse with
  `(fuse & 1) == 0`; `query_gpu_caps` returns the B8.4 GK107 profile
  (`display_present=1`, `max_heads=4`). Because `configure_live_display`
  reports no physical connectors for Kepler, `kms_query_connectors` uses the
  virtual DP connector (`nv_rs_virtual_edid`, 1440x900) and
  `kms_hw_commit_head` returns before touching `disp_bar0` — no Kepler
  Core/Window/Cursor register is written. That is the milestone floor, not
  real scanout: `card0` (226,0), `renderD128`, `fb0` (29,0),
  `/proc/fb = 0 nvidia-drmdrmfb`, `fbcon: nvidia-drmdrmfb (fb0) is primary
  device`, `Console: switching to colour frame buffer device 180x56`,
  `fb0` 1440x900 / stride 5888 / 32 bpp, userspace `mmap` write+readback OK
  (`smem_len=5300224`). Evidence: `live-probe-7-drm.log`,
  `live-probe-8-drm.log`.
  Console support was then verified at the pixel level (probe #9,
  `live-probe-9-console.log`): `fb0` was blanked (`blank=4`); after
  unblanking, the 5,300,224-byte mapping held 83,928 nonzero bytes, and
  writing a marker to `/dev/tty0` changed 2,556 bytes in that mapping. fbcon
  therefore renders live console output through this fbdev, not into a
  detached buffer.
  One real bug was found and fixed at the root: the synthetic-vblank work in
  `nvidia_rs_modeset` calls `nv_rs_drm_cb_vblank`, which searches
  `nv_rs_drm_devices`, but `nv_rs_drm_register_gpu()` published the device
  only after `nv_rs_drm_setup_fbdev()`. fbcon's takeover commit therefore
  armed a vblank event with no device to deliver it and waited out the 100 ms
  `drm_atomic_helper_wait_for_vblanks()` timeout (three `vblank wait timed
  out` warnings in probe #7). Moving the `list_add_tail()` between
  `drm_dev_register()` and `nv_rs_drm_setup_fbdev()` removes all of them;
  probe #8 reports `no vblank wait timeout`, no `WARN`/`Oops`, and unchanged
  taint. The remaining dmesg line is the harmless `drm.ko` `pixel format with
  alpha exposed but blend mode not setup` (a `drm_warn`, one per primary
  plane; the window path does not blend, matching the format list's XRGB
  use). Full offline gate green before and after: 2086 passed, 0 failed.
  Also: probe #7 (the detached variant that loaded the modules *before*
  unbinding nouveau) rebooted mbp113 at the unbind; the timeline and the new
  session/D-state gates are in
  `reports/incident-2026-12-09-mbp113-probe7-reboot.md`. Next step beyond the
  milestone: B9, the real scanout write path (DCB/EDID read, EVO Core/Window,
  SOR), still gated on the 470 reference reads.
- 2026-12-09 (B9.0 baseline): read-only capture with nouveau bound saved as
  `display-state/B9.0-FINDINGS.md` + `eDP-1-edid.bin`, `eDP-1-state.txt`,
  `kepler-display-regs.txt`, `gk107-vbios.rom`. It proves head 0 is already
  scanning the exact panel mode (htotal 3040 / vtotal 1852, 337.62 MHz,
  24 bpp) and that `card0-eDP-1` is SOR2 in DP mode with a trained 4-lane
  link (`0x640240 = 0x00000801`, `0x61d118 = 0x25252525`). The DCB enumerates
  DP on SOR2/SOR0/SOR3 and TMDS on SOR0/SOR1/SOR3.
- 2026-12-09 (B9.0b decision capture): one read-only post-unbind snapshot
  (`display-state/B9.0b-FINDINGS.md`). Nouveau's remove path clears the head
  raster, `HEAD_SET_CONTROL`, pixel clock and `SOR2 SET_CONTROL`, so warm
  handoff (Path A) and "retarget the live head" (Path D) are **dead** —
  measured, not guessed. What survives: the SOR2 normal-power field
  (`0x61d004` bit 0; bit 28 is a status bit), the trained 4-lane drive
  (`0x61d110..0x61d120`) and the panel power state; rebind restores the
  panel exactly. So the cheap first real-scanout path becomes **B1
  restore-from-snapshot** (re-program only what unbind cleared, no panel/AUX
  retraining), while **B2 full cold init** remains the durable deliverable.
  Path C (external DP/TMDS) can run in parallel when a monitor is attached.
  Two register mislabels from this capture were corrected in the B9.1 REA:
  `0x617010` is a per-head capability word, not SOR power, and SOR2's clock
  is `0x613300` (not `0x612300`, which is SOR0's).
- 2026-12-09 (B9.1 EVO REA): `REA.md` §B9.1 records the corrected address
  map, the core (`0x917d`, window `0x640000`, method `0x400+head*0x300`) and
  base (`0x917c`, window `0x641000+head*0x1000`, image methods `0x84/0xc0/
  0x400..0x410`) method maps, the `0x610490+ctrl*0x10` channel-init sequence,
  the display-instance RAMHT (0x10000 at `0x610010`, 0x1000 hash table) plus
  window-ctxdma construction (`0xfb000000`, `context=(obj_off<<10)|chid<<28|
  chid`), and the derived B1 restore sequence. Live decode also proves the
  bound head scans a **1440x900 base surface scaled 2x** to the 2880x1800
  panel (`0x6404b8` in vs `0x6404c0` out), so B1 must set the viewport pair,
  not only the raster. The GK107 base class fix (`0x917c` in the profile,
  `from_rm_class`, `is_evo_class`) is included; `cargo test -p nv-rs-core
  --lib display` = 90 passed. Next: implement B1 in the modeset module and
  run the offline gate before any silicon write.
