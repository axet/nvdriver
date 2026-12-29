# closed-driver-340 — NVIDIA 340.108 / GT216M oracle

Study workspace for the second notebook **mbp62** (MacBookPro6,2): NVIDIA
GT216M [GeForce GT 330M], PCI `10de:0a29` / Apple subsystem `106b:00c7`,
rev `a2`, 512 MiB GDDR3, VBIOS `70.16.58.0a.00`.  GT216 is Tesla 2.0 and
predates the 580.178.04 Maxwell floor; 340.108 is the final branch that
supports it.

## Target artifact

Official `NVIDIA-Linux-x86_64-340.108.run` (SHA-256
`c671d4f1b7c09bc1af079b98b447adb06d704b04f802f7045a611fa50133b71b`),
extracted with `sh NVIDIA-Linux-x86_64-340.108.run -x`.  The RM object is
`kernel/nv-kernel.o` (ELF64 relocatable, not stripped, SHA-256
`3f96873b00a2252fbb6610eb3ecc315ccc5b685a2fc7dd61a24a43ccac34b12e`,
size 14,248,040 bytes).  The object is not committed.

REA opened that object directly with Ghidra.  The shell-visible facts used
by the overlay are:

- `rm_is_supported_device` reads `PMC_BOOT_0` (`0x0`) and `PMC_BOOT_42`
  (`0xa00`) and passes both to the chip gate.
- `_nv002443rm` in `.rodata` is the 340 chip-tuple table: `0x8` bytes of
  symbol prefix followed by 91 12-byte rows
  `(soc_combined u32, architecture u32, implementation u32)`.
- Row 41 is `(0, 0x0a, 0x05)` = GT216 (`chip-tuples.json`).
- The fixed-card `nv-kernel.o` version strings are
  `rel/gpu_drv/r340/r340_00-1208`, branch `r340_00`; the 340 userspace
  package is 340.108.

## mbp62 observed identity (`[O]`)

Read-only mmap of `/sys/bus/pci/devices/0000:01:00.0/resource0` while
nouveau owned the card:

- `PMC_BOOT_0 = 0x0a5480a2`, `PMC_BOOT_1 = 0`, `PMC_BOOT_42 = 0x0a5a2309`.
- Both decode to `architecture = 0x0a`, `implementation = 0x05`; the first
  `BootId::decode` boot0 arch is `0x0a0` and the boot42 arch is `0x0a`.
- `lspci`: BAR0 16 MiB, BAR1 256 MiB, BAR3 32 MiB; LVDS 1680x1050,
  DP-1 disconnected; no Intel display controller in `lspci`.

## Exported RM-control catalogue

`tools/decode_rmapi_tables.py` recovers the 340 exported-control tables from
the same `nv-kernel.o`:

- Each exported method record is 16 bytes in `.rodata`:
  `{method_id u32 +0, flags_size u32 +4, handler u64 +8}`.  The low 16 bits
  of `flags_size` are the parameter size and the high 16 bits are flags.
- Each table is a contiguous 16-byte-aligned `.rodata` run terminated by a
  zero handler pointer with `flags_size = 0xffff`.  Zero-id placeholder
  records with a non-zero handler stay in the table.
- The upper 16 bits of every non-zero method ID name the external class ID.
  The table's constructor wrapper in `.text` loads its `.rodata` pointer as
  `rsi` and tail-jumps to `_nv015090rm`; `_nv015092rm` passes it to the
  lookup at `0x519d60`.
- 47 classes, 49 method tables (two classes have two tables; `0x307c` has
  two per-chip handlers for the same ID), 997 exported methods, 992 distinct
  method IDs.  `evidence/Tesla340RmControlCatalogue.{json,txt}` are the
  committed metadata fixtures; `src/nvidia/src/rmapi/tesla340_tables.rs` is
  generated from the JSON and exposed offline through
  `rmapi::tesla340_abi`.

## Allocation-parameter metadata

`tools/extract_resource_metadata.py` emulates the two pure 340 switches
`_nv008349rm` and `_nv015694rm` under Unicorn for every 16-bit class ID:
`_nv008349rm` returns the allocation-parameter size and whether a null
`pAllocParms` is allowed, while `_nv015694rm` ORs the class allocation flag
word into request `+0x14` and rejects a missing required pointer with `0x0d`.
252 classes are accepted; `evidence/Tesla340ResourceParameters.json` is the
committed fixture and `src/nvidia/src/rmapi/tesla340_resources.rs` exposes it
offline through `rmapi::tesla340_abi`.

## Class descriptors

`tools/extract_class_metadata.py` decodes the old 340 RM class-descriptor
table at `.rodata + 0x17c3c0`: 133 rows of 64 bytes (count word `0x85` at
`.rodata + 0x17e500`), with 110 live class rows and 23 empty `0xffffffff`
rows.  Each live row carries the class ID, the matching internal class ID
(`+0x28`), pre/alloc/post/free `.text` handlers and two raw flag words.
Three fallback descriptors follow the table at `.rodata + 0x17e520`,
`+0x17e560` and `+0x17e5a0`; the class lookup misses in `FUN_005fdde0`
select them from the parent handle record type.  `evidence/
Tesla340ClassMetadata.json` is the committed fixture and
`src/nvidia/src/rmapi/tesla340_classes.rs` exposes it offline through
`rmapi::tesla340_abi`.

## Parent-validation rules

`tools/extract_parent_rules.py` compiles the per-class parent-validation rules
recovered from the class pre-handlers, constructors and internal handle-record
type checks into `evidence/Tesla340ParentRules.json` (fixture SHA-256
`63db11ab6e591ca905f6b8dc58df3e44fb1d957deeaf9c0b197c2f81d8febc79`):
all 110 live classes are resolved (no unresolved rows).  Most rules are allowed
external parent-class sets; event classes `0x5`/`0x78`/`0x79`/`0x7e` and
`0xf1` record exact handle-record types, `0x83de` records the parent record's
own parent-channel type, and root/device/unchecked constructors carry their
unchecked status.  `tools/generate_tesla340_parents.py` renders this into
`src/nvidia/src/rmapi/tesla340_parents.rs` exposed through
`rmapi::tesla340_abi::find_parent_rule`.

## GT216 VRAM sizing

The 340.108 GPU HAL template used by the Tesla/Tesla 2.0 family entries carries
`_nv007078rm` at template offset `+0xf08` (`.rodata+0x21848`).  It reads
`NV_PFB_CSTATUS` at BAR0 `0x10020c` and forms the MiB count
`(raw >> 20) | ((raw & 1) << 12)`, then scales by `0x100000` before later
engine-side subtraction.  On mbp62 (`10de:0a29`) the register reads
`0x20000000` = 512 MiB, while the Pascal/Kepler/Maxwell words `0x100ce0` and
`0x11020c` read zero.  `mmu::vram::VramSizing::Gt216` implements this exact
formula and the diagnostic inventory path logs the raw register and decoded
capacity under `hardware_inventory=1`.

## Status

- `chip-tuples.json` and `provenance.json` are extracted fixtures for the
  `hardware::GT216_CHIPS` overlay; `rmapi::tesla340_abi` exposes the offline
  control, allocation-parameter, class-descriptor and parent-rule metadata.
- GT216 first open reads and logs the 340-derived VRAM size in diagnostic
  inventory mode.  Live on mbp62 (2026-12-29) the new driver logged
  `inventory 10020c 20000000` and `inventory vram 536870912 bytes
  (512 MiB)`, matching nouveau's independent `fb: 512 MiB GDDR3` report.
  The Rust pre-GSP HAL, runtime R340 userspace ABI profile and display path
  are not ported yet, so first open remains fail-closed with `-EOPNOTSUPP`
  (named `pci_target` plus `hardware_inventory=1`).
