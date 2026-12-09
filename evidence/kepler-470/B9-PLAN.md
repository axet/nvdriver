# B9 — real scanout on the GK107M (Kepler EVO)

Status: plan of record, 2026-12-09. Follows B8 (display profile + `card0` +
`gb0` + fbcon with the virtual DP connector and emulated scanout). This file
is the detailed plan; `PORT-PLAN.md` carries the summary and progress log.

## 1. Goal and exit criteria

Move the Kepler display path from *emulated* to *scanning out our pixels*:

1. `nvidia_rs_modeset` programs a Kepler display head so that the framebuffer
   it renders is the buffer the GPU scans out, on at least one **physical**
   output (internal eDP is the primary target; external DP/HDMI is acceptable).
2. Evidence, all four:
   - register readback: head enabled, timing matches the mode, window/base
     address matches our buffer;
   - the display engine's own check (head CRC or equivalent) agrees with a
     CRC computed over the framebuffer, or the visible test pattern is
     confirmed by the user;
   - `dmesg` shows no WARN/Oops and `taint` is unchanged;
   - teardown restores nouveau and `card0-eDP-1` returns to `enabled`.
3. The path is reproducible from a clean unbind (not only from a warm
   nouveau handoff). Warm handoff is allowed as an intermediate proof.

Explicit non-goals for this phase: HDMI audio, DP MST, HDCP, colour
management, multi-head, runtime PM, GSP.

## 2. What exists and what is missing

Reusable in tree today:

| Piece | Where | State |
| --- | --- | --- |
| DCB 4.x parse (device/connector/I2C/GPIO entries, head/OR masks) | `src/nvidia/src/gpu/rom_dcb.rs`, `display_outputs.rs` | ported + tests; not wired to Kepler |
| EDID 1.4 parse + mode extraction | `src/nvidia/src/gpu/display_kms.rs` | ported (NVDisplay DDC path) |
| DDC/I2C | `display_kms.rs` (`0x402c`), `pmgr_i2c.rs` (GV100 PMGR) | NVDisplay/GV100 only; Kepler needs its own controller/AUX |
| EVO channel numbering + user areas | `display_channels.rs` (`evo_v0205_channel_num`, `0x640000` core) | ported and live-verified |
| Channel object allocation via RM | `modeset_ffi.rs` (`nvdisp_dma_ch_alloc_params`, `kms_hw_commit_head`) | NVDisplay register path only |
| DRM vblank, fbdev, connector plumbing | `nvidia_rs_modeset.c`, `nvidia_rs_drm.c` | working on Kepler via virtual DP |
| Virtual EDID fallback | `nv_rs_virtual_edid` | working; to be replaced by real DCB/EDID |

Missing for real scanout:

1. **Pre-NVDisplay register map and method encoding.** The existing commit
   path writes `0x680000`-based NVDisplay registers and `UPDATE`; Kepler EVO
   is a different engine (`0x610000`/`0x616000`/`0x61c000` control blocks,
   `0x640000` channel user areas, `0x660xxx` method space).
2. **EVO pushbuffer submission.** Pre-NVDisplay heads/windows are programmed
   by methods submitted through the Core/Base display channels (pairs of
   method/value words in a pushbuffer, channel `put` advanced). The RM path
   in 470 allocates those channels; the tree has the allocation but no EVO
   method writer.
3. **SOR / PLL / panel power / backlight.** VPLL programming for the panel
   mode, eDP link training over AUX, panel power-up/down sequencing, PWM
   backlight.
4. **Kepler DDC/AUX read path** (to read the real panel EDID instead of the
   virtual one) and DCB→connector→SOR/head wiring for Kepler.
5. **Modeset decision logic:** `configure_live_display` currently forces
   `connected = 0` for Kepler; `kms_hw_commit_head` early-returns when
   `has_physical_connectors` is false.

## 3. Hardware model (hypothesis, to be pinned by 470 REA)

Confirmed against the *open* nouveau driver for the same silicon; the 470
binary remains the authority for every value used in the driver.

- `0x610000`: display top level (interrupts, supervisor, per-channel control
  at `0x610490 + ctrl*0x10` on GF119-class, `0x610200` on NV50-class).
- `0x640000 + ch*0x1000`: channel DMA user area. GF119 numbering: Core 0,
  Base 1, Overlay 5, Overlay-imm 9, Cursor-imm 13.
- `0x616000 + sor*0x800`: SOR "asy" control (power, protocol, backlight at
  `+0x084`, HDMI at `+0x798`).
- `0x61c000 + sor*0x800`: SOR link block (DP: `0x61c10c` control, `0x61c118`
  drive, `0x61c004` power, AUX).
- `0x612300 + sor*0x800`: SOR clock/PLL divider.
- `0x640200 + sor*0x20`: EVO `SetControlOutputResource` (protocol bits 8..11,
  head bits 0..3). Head state mirrors at `0x640414 + head*0x300` (htotal/
  vtotal, sync ends, blank ends, pixel clock).
- `0x660000`..: Core channel method shadow space; `0x661000`..: Base/Window.

The live snapshot in `evidence/kepler-470/display-state/` records which of
these are real on this part and what nouveau left programmed.

## 4. Candidate scanout paths (try all; silicon decides)

The user's rule: enumerate the paths, do not preselect one.

**Path A — warm handoff, panel already lit.**
Unbind nouveau while the eDP panel is on; the SOR is trained, VPLL runs, and
the panel is powered. Load `nvidia_rs`, point the existing head/window at our
buffer, leave SOR/PLL/panel untouched.
- Cheapest and highest probability of first visible pixels.
- Risk: nouveau's remove path (`nv50_disp_fini`) disables display interrupts
  and channels, and runtime PM may power the engine down. If the head keeps
  scanning after unbind, A is viable; if it does not, A is dead.
- Decided by experiment B9.0b (read-only register capture after unbind).

**Path B — cold init from an unbound GPU.**
Full sequence: VPLL, SOR power, eDP link training via AUX/DPCD, panel power
sequence, head/window/immediate programming, backlight. This is the durable
path and the real deliverable; A only shortens time-to-first-pixels.

**Path C — external output first.**
If the DCB says an HDMI/DP port is wired to this GPU, TMDS/DP on an external
monitor may be easier to verify visually than the internal panel (no panel
power sequencing, no backlight). Enumerate DCB entries and prefer an external
port for the first *visible* proof if a monitor is attached.

**Path D — reuse nouveau's programmed head but not its buffer.**
If A shows the head still scans after unbind, first proof can be even
smaller: change only the window/base surface address to our buffer (one
pushbuffer method), no timing change. Then grow to full modeset.

Decision gates:
- B9.0b: head enabled + panel lit after nouveau unbind? → Path A/D first.
- DCB shows an external port? → Path C in parallel.
- Otherwise Path B, with A/D attempted first because it is cheaper.

## 5. Phase ladder

**B9.0 — safe live snapshot (this session).** Read-only: EDID and mode from
`/sys/class/drm/card0-eDP-1`, current `/proc/fb`, and a BAR0 dump of the EVO
blocks (no writes, nouveau stays bound). Output:
`evidence/kepler-470/display-state/`.

**B9.0b — post-unbind state capture (one unbind, no module).** With the
desktop stopped and the same gates as the DRM bring-up: unbind nouveau,
immediately dump the same BAR0 ranges, then rebind nouveau and restore
`graphical.target`. Answers Path A/D feasibility without loading our driver.
No writes to display registers.

**B9.1 — 470 REA.** Decompile and map, in this order:
1. EVO channel method tables and pushbuffer submission (`dispAllocChannel`,
   core/base channel `put`, method encodings for head control/timing,
   window image/format/offset, update/notify).
2. SOR: power, protocol, DP link training + DPCD/AUX transactions, eDP panel
   power sequencing, backlight PWM.
3. VPLL programming for 2880x1800 (and 1920x1080/1440x900 fallbacks).
4. DCB → connector → SOR/head mapping, I2C/AUX port selection, EDID read.
Deliverable: REA.md §B9 with exact registers/methods/sequences, each value
cross-checked against the B9.0 snapshot and against 470 code, never guessed.

**B9.2 — offline implementation and oracles.** `display_evo.rs` (head/window
programming and pushbuffer writer), modeset pre-NVDisplay commit path, DCB
and EDID wiring. Unit tests plus Unicorn/mock register oracles against
recorded 470 sequences; `tools/validate_all.sh --offline` green.

**B9.3 — silicon, Path A/D then B.** Detached probe with test pattern and
register readback; CRC and/or user-visible confirmation; automatic rollback.
Stop at the first divergence and REA the difference (7-step loop).

**B9.4 — modes and console.** Native 2880x1800 (or the highest stable mode),
1080p, fbcon at the real mode, DPMS/blank, backlight.

**B9.5 — external outputs and teardown.** Any DCB external port, then the
full restore path and parity notes.

## 6. Verification

- **Register readback** immediately after programming: head control enabled,
  htotal/vtotal/sync values equal to the mode, window/base address equal to
  the GEM buffer's VRAM/physical address, SOR protocol/head bits correct.
- **Engine-side pixel check:** head CRC if 470 exposes one on Kepler
  (`NV_PDISP_HEAD_SET_CRC_*` equivalent), compared with a CPU CRC over the
  same buffer, sampled on a static test pattern.
- **Visual:** a fixed pattern (colour bars + a moving block) with an explicit
  ask to the user to confirm; time-boxed, then automatic restore.
- **dmesg/taint:** no WARN/Oops, taint unchanged, no new D-state tasks.
- **Restore:** rebind nouveau, `graphical.target` active, `card0-eDP-1`
  `enabled`, panel lit. If nouveau cannot restore the panel, stop and report
  (a reboot is the user's call, per the machine rules).

## 7. Safety

- Reuse the hard-won DRM probe order: stop desktop **and** user session,
  verify no GPU client in D state / holding `/dev/dri`, unbind nouveau, then
  load modules; EXIT trap always restores.
- `panic_on_oops=1`, `panic=30`, `hung_task_panic=1` for the run; restore on
  exit. Watchdog stays armed.
- Take a full display-register snapshot **before** the first write, and keep
  the raw values for rollback/diff.
- Never touch i915, never reset the GPU, never unbind with a live session.
- A bad SOR/panel sequence can leave the panel dark while the machine is
  healthy; that is recoverable with a nouveau rebind (full modeset). A
  machine that stops answering SSH is the user's reboot decision; the
  emergency script stays available.
- Every unbind run gets its own `timeout`; a timeout is a stop signal.

## 8. Risks

| Risk | Mitigation |
| --- | --- |
| Wrong VPLL/SOR values → panel dark or unstable | REA each value, snapshot before/after, fallback mode first |
| eDP link training hangs on AUX | short per-transaction timeouts, stop on first timeout, never retry blindly |
| Panel power sequencing wrong | REA 470 sequence exactly; keep panel power as the last step of a mode set |
| Engine keeps scanning nouveau's buffer after unbind | B9.0b decides; if so, first change only the surface address |
| Nouveau cannot restore the panel after our writes | snapshot + nouveau rebind; if it fails, report, do not reboot |
| Display channel pushbuffer faults | read the channel error registers, dump method/data, REA the failing method |

## 9. Immediate next actions

1. B9.0 snapshot (EDID, mode list, EVO register dump) — safe, now.
2. B9.0b post-unbind capture — one unbind, read-only, decides Path A/D.
3. B9.1 decompilation batch starting from the offsets confirmed by 1–2,
   then the SOR/PLL/panel functions.
