//! Synthetic execution of the small GPFIFO pushbuffers that 470 userspace submits to
//! Kepler channels while the diagnostic `runtime_engines=0` path has no live engine
//! (`SD-1951f`).
//!
//! The parser understands the counted method headers used by 470 libcuda
//! (increment, non-increment and increment-once), tracks `SET_OBJECT` class per
//! subchannel, and performs the semaphore release forms emitted by the GR
//! (`0xa0c0`: methods `0x1b00..0x1b0c`) and copy (`0xa0b5`: `SET_SEMAPHORE_A/B/PAYLOAD`
//! at `0x240..0x248` followed by `LAUNCH_DMA` at `0x300`) classes. Other methods are
//! skipped without changing the stream position.

/// Minimal little-endian memory interface used by [`execute_pushbuffer`].
///
/// Word access is enough for pushbuffer headers and methods; the byte helpers
/// have defaults built from `read32`/`write32` and may be overridden to reach
/// backing memory in larger contiguous chunks.
pub trait PushIo {
    /// Reads one 32-bit little-endian word at GPU virtual address `va`.
    fn read32(&mut self, va: u64) -> Option<u32>;
    /// Writes one 32-bit little-endian word at GPU virtual address `va`.
    fn write32(&mut self, va: u64, value: u32) -> bool;
    /// Reads `out.len()` bytes starting at `va`.
    fn read_bytes(&mut self, mut va: u64, out: &mut [u8]) -> bool {
        let mut done = 0usize;
        while done < out.len() {
            let shift = (va & 3) as usize;
            let Some(word) = self.read32(va & !3) else {
                return false;
            };
            let mut bytes = [0u8; 4];
            crate::le::idx::put_u32(&mut bytes, 0, word);
            let count = core::cmp::min(4 - shift, out.len() - done);
            let mut i = 0usize;
            while i < count {
                out[done + i] = bytes[shift + i];
                i += 1;
            }
            done += count;
            va = va.wrapping_add(count as u64);
        }
        true
    }
    /// A channel executed the host `NON_STALL_INTERRUPT` method (0x20).
    fn non_stall_interrupt(&mut self, _value: u32) {}
    /// Writes `bytes` starting at `va`.
    fn write_bytes(&mut self, mut va: u64, bytes: &[u8]) -> bool {
        let mut done = 0usize;
        while done < bytes.len() {
            let aligned = va & !3;
            let shift = (va & 3) as usize;
            let count = core::cmp::min(4 - shift, bytes.len() - done);
            let mut word = [0u8; 4];
            if shift != 0 || count != 4 {
                let Some(existing) = self.read32(aligned) else {
                    return false;
                };
                crate::le::idx::put_u32(&mut word, 0, existing);
            }
            let mut i = 0usize;
            while i < count {
                word[shift + i] = bytes[done + i];
                i += 1;
            }
            if !self.write32(aligned, crate::le::idx::u32(&word, 0)) {
                return false;
            }
            done += count;
            va = va.wrapping_add(count as u64);
        }
        true
    }
}

const CLASS_3D_KEPLER: u32 = 0xa097;
const CLASS_COMPUTE_KEPLER: u32 = 0xa0c0;
const CLASS_COPY_KEPLER: u32 = 0xa0b5;
const CLASS_TWOD_FERMI: u32 = 0x902d;
const CLASS_INLINE_TO_MEMORY_KEPLER: u32 = 0xa140;

const CE_LAUNCH_DMA: u32 = 0x300;

const REMAP_CONST_A: u32 = 4;
const REMAP_CONST_B: u32 = 5;

fn copy_bytes(io: &mut impl PushIo, mut src: u64, mut dst: u64, mut len: u32) -> bool {
    let mut buf = [0u8; 64];
    while len != 0 {
        let count = core::cmp::min(len, buf.len() as u32) as usize;
        if !io.read_bytes(src, &mut buf[..count]) {
            return false;
        }
        if !io.write_bytes(dst, &buf[..count]) {
            return false;
        }
        src = src.wrapping_add(count as u64);
        dst = dst.wrapping_add(count as u64);
        len -= count as u32;
    }
    true
}

fn remap_memset(
    io: &mut impl PushIo,
    dst: u64,
    line_length: u32,
    line_count: u32,
    components: u32,
    const_a: u32,
    const_b: u32,
) -> bool {
    let lines = line_count.max(1);
    let elements = u64::from(line_length) * u64::from(lines);
    let component_bytes = ((components >> 16) & 3) + 1;
    let num_dst = ((components >> 24) & 3) + 1;
    if num_dst > 2 {
        return false;
    }
    let element_bytes = (component_bytes * num_dst) as usize;
    let mut element = [0u8; 8];
    let mut comp = 0u32;
    while comp < num_dst {
        let selector = if comp == 0 {
            components & 7
        } else {
            (components >> 4) & 7
        };
        let value = match selector {
            REMAP_CONST_A => const_a,
            REMAP_CONST_B => const_b,
            _ => return false,
        };
        let mut word = [0u8; 4];
        crate::le::idx::put_u32(&mut word, 0, value);
        let base = (comp * component_bytes) as usize;
        let len = component_bytes as usize;
        crate::le::idx::copy(&mut element[base..base + len], &word[..len]);
        comp += 1;
    }
    let mut index = 0u64;
    while index < elements {
        if !io.write_bytes(
            dst.wrapping_add(index.wrapping_mul(element_bytes as u64)),
            &element[..element_bytes],
        ) {
            return false;
        }
        index += 1;
    }
    true
}

/// Decodes a Kepler GPFIFO entry into `(pushbuffer_va, byte_length)`.
///
/// Bits 9:8 are entry flags (Kepler CUDA sets bit 9; the engine-form encoding sets bit 8);
/// the address is `low[31:2] | (high[7:0] << 32)` and the 21-bit dword count is
/// `high[30:10]` (bit 31 is `SYNC_WAIT`, not part of the count).
pub fn decode_gpfifo_entry(entry: u64) -> Option<(u64, u32)> {
    let lo = entry as u32;
    let hi = (entry >> 32) as u32;
    let dwords = (hi >> 10) & 0x001f_ffff;
    if dwords == 0 {
        return None;
    }
    let va = u64::from(lo & !3) | (u64::from(hi & 0xff) << 32);
    Some((va, dwords * 4))
}

/// Per-channel method state carried across pushbuffers in one executable GPFIFO scan:
/// `SET_OBJECT` class selection persists on the real channel until changed.
#[derive(Clone, Copy)]
pub struct PushState {
    classes: [u32; 8],
    host_sem_hi: u32,
    host_sem_lo: u32,
    host_sem_payload: u32,
    ce_sem_hi: u32,
    ce_sem_lo: u32,
    ce_payload: u32,
    ce_src_hi: u32,
    ce_src_lo: u32,
    ce_dst_hi: u32,
    ce_dst_lo: u32,
    ce_line_length: u32,
    ce_line_count: u32,
    ce_remap_a: u32,
    ce_remap_b: u32,
    ce_remap_components: u32,
    gr_upload: u64,
    gr_qmd: u64,
    gr_sem_hi: u32,
    gr_sem_lo: u32,
    gr_sem_payload: u32,
    notify_hi: [u32; 8],
    notify_lo: [u32; 8],
    pending_opcode: u8,
    pending_sub: u8,
    pending_index: u32,
    pending_count: u32,
    pending_first_method: u32,
}

impl Default for PushState {
    fn default() -> Self {
        Self::new()
    }
}

impl PushState {
    pub const fn new() -> Self {
        Self {
            classes: [0; 8],
            host_sem_hi: 0,
            host_sem_lo: 0,
            host_sem_payload: 0,
            ce_sem_hi: 0,
            ce_sem_lo: 0,
            ce_payload: 0,
            ce_src_hi: 0,
            ce_src_lo: 0,
            ce_dst_hi: 0,
            ce_dst_lo: 0,
            ce_line_length: 0,
            ce_line_count: 0,
            ce_remap_a: 0,
            ce_remap_b: 0,
            ce_remap_components: 0,
            gr_upload: 0,
            gr_qmd: 0,
            gr_sem_hi: 0,
            gr_sem_lo: 0,
            gr_sem_payload: 0,
            notify_hi: [0; 8],
            notify_lo: [0; 8],
            pending_opcode: 0,
            pending_sub: 0,
            pending_index: 0,
            pending_count: 0,
            pending_first_method: 0,
        }
    }
}

fn read_u64(io: &mut impl PushIo, va: u64) -> Option<u64> {
    let lo = io.read32(va)?;
    let hi = io.read32(va.wrapping_add(4))?;
    Some((u64::from(hi) << 32) | u64::from(lo))
}

/// Executes the two built-in 470 CUDA copy kernels submitted through a Kepler QMD
/// (`SEND_PCAS_A/B`) and releases the QMD completion semaphore. Other QMD payloads
/// still report their release so waiters do not stall while engine execution is absent.
fn qmd_word(io: &mut impl PushIo, qmd: u64, index: u32) -> Option<u32> {
    io.read32(qmd.wrapping_add(u64::from(index) * 4))
}

fn launch_qmd(io: &mut impl PushIo, qmd: u64) -> bool {
    let program = qmd_word(io, qmd, 8).unwrap_or(0);
    let cta_width = qmd_word(io, qmd, 12).unwrap_or(0);
    let release_lo = qmd_word(io, qmd, 23).unwrap_or(0);
    let release_word = qmd_word(io, qmd, 24).unwrap_or(0);
    let release_payload = qmd_word(io, qmd, 25).unwrap_or(0);
    let cb0_lo = qmd_word(io, qmd, 29).unwrap_or(0);
    let cb0_hi = qmd_word(io, qmd, 30).unwrap_or(0) & 0xff;
    let cb0 = u64::from(cb0_lo) | (u64::from(cb0_hi) << 32);
    let dst = read_u64(io, cb0.wrapping_add(0x140)).unwrap_or(0);
    let src = read_u64(io, cb0.wrapping_add(0x148)).unwrap_or(0);
    let count_words = io.read32(cb0.wrapping_add(0x150)).unwrap_or(0);
    let bytes = match program {
        0x6b700 => count_words.saturating_mul(4),
        0x6cc80 => cta_width.saturating_mul(4096),
        _ => 0,
    };
    if bytes != 0 && dst != 0 && src != 0 {
        let _ = copy_bytes(io, src, dst, bytes);
    }
    if release_lo != 0 || release_word & 0xff != 0 {
        let addr = u64::from(release_lo) | (u64::from(release_word & 0xff) << 32);
        if addr != 0 {
            let _ = io.write32(addr, release_payload);
        }
    }
    true
}

/// Writes the 16-byte `NvNotification` the GPU's `NOTIFY` method emits at `addr`:
/// a zero timestamp and info fields, and `status = 0` (`DONE_SUCCESS`). 470 userspace
/// initializes the status word to `0xffff` and polls for it to change.
fn write_notify(io: &mut impl PushIo, addr: u64) -> bool {
    io.write32(addr, 0)
        && io.write32(addr.wrapping_add(4), 0)
        && io.write32(addr.wrapping_add(8), 0)
        && io.write32(addr.wrapping_add(12), 0)
}

fn apply_method(
    io: &mut impl PushIo,
    state: &mut PushState,
    opcode: u32,
    first_method: u32,
    sub: usize,
    i: u32,
    value: u32,
) {
    let method = match opcode {
        1 => first_method + i * 4,
        3 | 4 => first_method,
        5 if i == 0 => first_method,
        5 => first_method + 4,
        _ => return,
    };
    if sub < state.classes.len() && method == 0 && i == 0 {
        state.classes[sub] = value;
        return;
    }
    // Host (`A06F`) methods ignore the subchannel field of their header.
    match method {
        0x10 => state.host_sem_hi = value & 0xff,
        0x14 => state.host_sem_lo = value & !3,
        0x18 => state.host_sem_payload = value,
        0x1c if value & 0xf == 2 => {
            let addr = (u64::from(state.host_sem_hi) << 32) | u64::from(state.host_sem_lo);
            let _ = io.write32(addr, state.host_sem_payload);
        }
        _ => {}
    }
    if method == 0x20 {
        io.non_stall_interrupt(value);
    }
    let class = state.classes.get(sub).copied().unwrap_or(0);
    if matches!(
        class,
        CLASS_3D_KEPLER | CLASS_COMPUTE_KEPLER | CLASS_TWOD_FERMI | CLASS_INLINE_TO_MEMORY_KEPLER
    ) {
        match method {
            0x104 => state.notify_hi[sub] = value,
            0x108 => state.notify_lo[sub] = value,
            0x10c => {
                let addr =
                    (u64::from(state.notify_hi[sub]) << 32) | u64::from(state.notify_lo[sub]);
                if addr != 0 {
                    let _ = write_notify(io, addr);
                }
            }
            _ => {}
        }
    }
    if class == CLASS_3D_KEPLER || class == CLASS_COMPUTE_KEPLER {
        match method {
            0x188 => {
                state.gr_upload = (state.gr_upload & 0xffff_ffff) | (u64::from(value) << 32);
            }
            0x18c => {
                state.gr_upload = (state.gr_upload & !0xffff_ffff) | u64::from(value);
            }
            0x1b4 => {
                let _ = io.write32(state.gr_upload, value);
                state.gr_upload = state.gr_upload.wrapping_add(4);
            }
            0x1b00 => state.gr_sem_hi = value,
            0x1b04 => state.gr_sem_lo = value,
            0x1b08 => state.gr_sem_payload = value,
            0x1b0c => {
                if value & 3 == 0 {
                    let addr = (u64::from(state.gr_sem_hi) << 32) | u64::from(state.gr_sem_lo);
                    let _ = io.write32(addr, state.gr_sem_payload);
                }
            }
            0x2b4 => state.gr_qmd = u64::from(value) << 8,
            0x2bc if value != 0 => {
                let _ = launch_qmd(io, state.gr_qmd);
            }
            _ => {}
        }
    } else if class == CLASS_COPY_KEPLER {
        match method {
            0x240 => state.ce_sem_hi = value,
            0x244 => state.ce_sem_lo = value,
            0x248 => state.ce_payload = value,
            0x400 => state.ce_src_hi = value,
            0x404 => state.ce_src_lo = value,
            0x408 => state.ce_dst_hi = value,
            0x40c => state.ce_dst_lo = value,
            0x418 => state.ce_line_length = value,
            0x41c => state.ce_line_count = value,
            0x700 => state.ce_remap_a = value,
            0x704 => state.ce_remap_b = value,
            0x708 => state.ce_remap_components = value,
            CE_LAUNCH_DMA => {
                let remap = value & (1 << 10) != 0;
                let dtype = value & 3;
                if dtype != 0 {
                    let src = (u64::from(state.ce_src_hi) << 32) | u64::from(state.ce_src_lo);
                    let dst = (u64::from(state.ce_dst_hi) << 32) | u64::from(state.ce_dst_lo);
                    if remap {
                        let _ = remap_memset(
                            io,
                            dst,
                            state.ce_line_length,
                            state.ce_line_count,
                            state.ce_remap_components,
                            state.ce_remap_a,
                            state.ce_remap_b,
                        );
                    } else if state.ce_line_length != 0 {
                        let _ = copy_bytes(io, src, dst, state.ce_line_length);
                    }
                }
                let kind = (value >> 3) & 3;
                if kind != 0 {
                    let addr = (u64::from(state.ce_sem_hi) << 32) | u64::from(state.ce_sem_lo);
                    let _ = io.write32(addr, state.ce_payload);
                }
            }
            _ => {}
        }
    }
}

/// Executes the pushbuffer `[base, base + bytes)` through `io`, updating `state`.
///
/// Method data may continue in the next GPFIFO entry's pushbuffer segment: an
/// unfinished header body leaves its remaining word count in `state` and this
/// call returns `true` after the segment's bytes are consumed. Returns `false`
/// on a short/garbled read or an unknown header opcode.
pub fn execute_pushbuffer(
    io: &mut impl PushIo,
    state: &mut PushState,
    base: u64,
    bytes: u32,
) -> bool {
    let mut offset = 0u32;
    loop {
        if offset >= bytes {
            return true;
        }
        if state.pending_count != 0 {
            let Some(value) = io.read32(base + u64::from(offset)) else {
                return false;
            };
            offset += 4;
            let opcode = u32::from(state.pending_opcode);
            let first = state.pending_first_method;
            let sub = usize::from(state.pending_sub);
            let index = state.pending_index;
            apply_method(io, state, opcode, first, sub, index, value);
            state.pending_index += 1;
            state.pending_count -= 1;
            if state.pending_count == 0 {
                state.pending_index = 0;
            }
            continue;
        }
        if bytes - offset < 4 {
            return false;
        }
        let Some(header) = io.read32(base + u64::from(offset)) else {
            return false;
        };
        offset += 4;
        let opcode = header >> 29;
        // SEC_OP 0 is the tertiary-control group: SET/STORE/USE_SUBDEVICE_MASK
        // (tert_op 1/2/3) and the NOP 0, none of which has method data.
        if opcode == 0 {
            continue;
        }
        // END_PB_SEGMENT: no later entry of this pushbuffer is decoded.
        if opcode == 7 {
            return true;
        }
        let immediate = opcode == 4;
        let count = if immediate {
            1
        } else {
            (header >> 16) & 0x1fff
        };
        let sub = ((header >> 13) & 7) as usize;
        // Method address is a dword address in bits 11:0; bit 12 is reserved.
        let first_method = (header & 0x0fff) << 2;
        if count == 0 {
            continue;
        }
        if !matches!(opcode, 1 | 3 | 4 | 5) {
            return false;
        }
        if immediate {
            let value = (header >> 16) & 0x1fff;
            apply_method(io, state, opcode, first_method, sub, 0, value);
            continue;
        }
        let words = count.min((bytes - offset) / 4);
        for i in 0..words {
            let Some(value) = io.read32(base + u64::from(offset) + u64::from(i) * 4) else {
                return false;
            };
            apply_method(io, state, opcode, first_method, sub, i, value);
        }
        offset += words * 4;
        if words < count {
            state.pending_opcode = opcode as u8;
            state.pending_sub = sub as u8;
            state.pending_index = words;
            state.pending_count = count - words;
            state.pending_first_method = first_method;
            return true;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Mem {
        words: [(u64, u32); 256],
        len: usize,
        writes: [(u64, u32); 64],
        nwrites: usize,
        nonstall: usize,
    }

    impl Mem {
        fn new() -> Self {
            Self {
                words: [(0, 0); 256],
                len: 0,
                writes: [(0, 0); 64],
                nwrites: 0,
                nonstall: 0,
            }
        }

        fn put(&mut self, base: u64, words: &[u32]) {
            for (i, word) in words.iter().enumerate() {
                assert!(self.len < self.words.len());
                self.words[self.len] = (base + (i as u64) * 4, *word);
                self.len += 1;
            }
        }

        fn written(&self, va: u64) -> Option<u32> {
            self.writes[..self.nwrites]
                .iter()
                .find(|(addr, _)| *addr == va)
                .map(|(_, value)| *value)
        }
    }

    impl PushIo for Mem {
        fn read32(&mut self, va: u64) -> Option<u32> {
            self.words[..self.len]
                .iter()
                .find(|(addr, _)| *addr == va)
                .map(|(_, value)| *value)
        }

        fn write32(&mut self, va: u64, value: u32) -> bool {
            if self.nwrites >= self.writes.len() {
                return false;
            }
            self.writes[self.nwrites] = (va, value);
            self.nwrites += 1;
            true
        }

        fn non_stall_interrupt(&mut self, _value: u32) {
            self.nonstall += 1;
        }
    }

    #[test]
    fn decodes_gpfifo_entry_address_length_and_flags() {
        assert_eq!(
            decode_gpfifo_entry(0x8602_0014_0000),
            Some((0x2_0014_0000, 132))
        );
        assert_eq!(
            decode_gpfifo_entry(0x2202_0054_0000),
            Some((0x2_0054_0000, 32))
        );
        assert_eq!(decode_gpfifo_entry(0), None);
        // SYNC_WAIT (bit 31 of GP_ENTRY1) is not part of LENGTH.
        assert_eq!(
            decode_gpfifo_entry(0x8000_0401_0000_1a20),
            Some((0x1_0000_1a20, 4))
        );
    }

    #[test]
    fn gr_pushbuffer_releases_semaphore() {
        let mut mem = Mem::new();
        mem.put(
            0x2001_4000,
            &[0x2001_2000, 0xa0c0, 0x2004_26c0, 0x2, 0x2fff0, 1, 0],
        );
        assert!(execute_pushbuffer(
            &mut mem,
            &mut PushState::new(),
            0x2001_4000,
            28
        ));
        assert_eq!(mem.written(0x2000_2fff0), Some(1));
    }

    #[test]
    fn ce_pushbuffer_releases_semaphore() {
        let mut mem = Mem::new();
        mem.put(
            0x2005_4000,
            &[
                0x2001_8000,
                0xa0b5,
                0x2003_8090,
                0x2,
                0x2ffe0,
                1,
                0x2001_80c0,
                0x14,
            ],
        );
        assert!(execute_pushbuffer(
            &mut mem,
            &mut PushState::new(),
            0x2005_4000,
            32
        ));
        assert_eq!(mem.written(0x2000_2ffe0), Some(1));
    }

    #[test]
    fn immediate_data_method_is_parsed_without_body() {
        let mut mem = Mem::new();
        let words = [
            0x2001_2000,
            0xa097,
            0x8101_043e, // immediate data method 0x10f8, value 0x101
            0x2003_26c0,
            2,
            0x2fffc,
            0x55,
            0x8000_054d, // immediate data method 0x1534, value 0
            0x2001_26c3,
            0,
        ];
        mem.put(0x2001_4000, &words);
        assert!(execute_pushbuffer(
            &mut mem,
            &mut PushState::new(),
            0x2001_4000,
            (words.len() * 4) as u32
        ));
        assert_eq!(mem.written(0x2000_2fffc), Some(0x55));
    }

    #[test]
    fn split_report_semaphore_headers_release() {
        let mut mem = Mem::new();
        let words = [
            0x2001_2000,
            0xa097,
            0x2002_26c0,
            2,
            0x2fff8,
            0x2001_26c2,
            0x1234_5678,
            0x2001_26c3,
            0,
        ];
        mem.put(0x2001_4000, &words);
        assert!(execute_pushbuffer(
            &mut mem,
            &mut PushState::new(),
            0x2001_4000,
            (words.len() * 4) as u32
        ));
        assert_eq!(mem.written(0x2000_2fff8), Some(0x1234_5678));
    }

    #[test]
    fn kepler_3d_pushbuffer_releases_semaphore() {
        let mut mem = Mem::new();
        mem.put(
            0x2001_4000,
            &[0x2001_2000, 0xa097, 0x2004_26c0, 0x2, 0x2fff4, 9, 0],
        );
        assert!(execute_pushbuffer(
            &mut mem,
            &mut PushState::new(),
            0x2001_4000,
            28
        ));
        assert_eq!(mem.written(0x2000_2fff4), Some(9));
    }

    #[test]
    fn gr_inline_upload_writes_dwords_to_target() {
        let mut mem = Mem::new();
        let words = [
            0x2001_2000,
            0xa0c0,
            0x2002_2062,
            0x7,
            0xe20000,
            0x2002_2060,
            0x8,
            1,
            0x2001_206c,
            0x41,
            0x6002_206d,
            0x11223344,
            0x55667788,
        ];
        mem.put(0x2001_4000, &words);
        assert!(execute_pushbuffer(
            &mut mem,
            &mut PushState::new(),
            0x2001_4000,
            (words.len() * 4) as u32
        ));
        assert_eq!(mem.written(0x7_00e20000), Some(0x11223344));
        assert_eq!(mem.written(0x7_00e20004), Some(0x55667788));
    }

    #[test]
    fn ce_copy_and_memset_run_before_semaphore() {
        let mut io = Mem::new();
        io.put(0x1000, &[0x11, 0x22]);
        // CE copy 8 bytes src 0x1000 -> dst 0x2000, then sem release payload 7.
        let copy_words = [
            0x2001_8000,
            0xa0b5,
            0x2004_8100,
            0,
            0x1000,
            0,
            0x2000,
            0x2001_8106,
            8,
            0x2001_80c0,
            0x182,
            0x2003_8090,
            0,
            0x2ffe0,
            7,
            0x2001_80c0,
            0x1c,
        ];
        io.put(0x2001_4000, &copy_words);
        assert!(execute_pushbuffer(
            &mut io,
            &mut PushState::new(),
            0x2001_4000,
            (copy_words.len() * 4) as u32
        ));
        assert_eq!(io.written(0x2000), Some(0x11));
        assert_eq!(io.written(0x2004), Some(0x22));
        assert_eq!(io.written(0x2ffe0), Some(7));

        // Memset 16 bytes with CONST_A 0x5a5a5a5a (the exact 470 libcuda form).
        let memset_words = [
            0x2001_8000,
            0xa0b5,
            0x2001_81c0,
            0x5a5a5a5a,
            0x2001_81c2,
            0x30004,
            0x2001_8107,
            1,
            0x2002_8102,
            0,
            0x3000,
            0x2001_8106,
            4,
            0x2001_80c0,
            0x586,
        ];
        io.put(0x2001_4100, &memset_words);
        assert!(execute_pushbuffer(
            &mut io,
            &mut PushState::new(),
            0x2001_4100,
            (memset_words.len() * 4) as u32
        ));
        assert_eq!(io.written(0x3000), Some(0x5a5a5a5a));
        assert_eq!(io.written(0x300c), Some(0x5a5a5a5a));
    }

    #[test]
    fn qmd_copy_kernel_and_release_run() {
        let mut mem = Mem::new();
        // QMD at 0x4000: small copy kernel (0x6b700), CB0 at 0x3000.
        let mut qmd = [0u32; 31];
        qmd[8] = 0x6b700;
        qmd[12] = 1;
        qmd[23] = 0x87fbc;
        qmd[24] = 0x8000_0002;
        qmd[25] = 6;
        qmd[29] = 0x3000;
        qmd[30] = 0;
        mem.put(0x4000, &qmd);
        let mut args = [0u32; 6];
        args[0] = 0x5000;
        args[1] = 0;
        args[2] = 0x6000;
        args[3] = 0;
        args[4] = 2; // two dwords (8 bytes)
        mem.put(0x3140, &args);
        mem.put(0x6000, &[0x11223344, 0x55667788]);
        let words = [
            0x2001_2000,
            0xa0c0,
            0x2001_20ad,
            0x40, // QMD 0x4000 >> 8
            0x2001_20af,
            3,
        ];
        mem.put(0x2001_4000, &words);
        assert!(execute_pushbuffer(
            &mut mem,
            &mut PushState::new(),
            0x2001_4000,
            (words.len() * 4) as u32
        ));
        assert_eq!(mem.written(0x5000), Some(0x11223344));
        assert_eq!(mem.written(0x5004), Some(0x55667788));
        assert_eq!(mem.written(0x2_0008_7fbc), Some(6));
    }

    #[test]
    fn set_object_persists_across_pushbuffers() {
        let mut mem = Mem::new();
        mem.put(0x2001_4000, &[0x2001_2000, 0xa0c0]);
        mem.put(0x2001_4100, &[0x2004_26c0, 0x2, 0x2fff0, 0x26, 0]);
        let mut state = PushState::new();
        assert!(execute_pushbuffer(&mut mem, &mut state, 0x2001_4000, 8));
        assert!(execute_pushbuffer(&mut mem, &mut state, 0x2001_4100, 20));
        assert_eq!(mem.written(0x2000_2fff0), Some(0x26));
    }

    #[test]
    fn notify_writes_completion_status() {
        let mut mem = Mem::new();
        let words = [0x2001_2000, 0xa097, 0x2003_2041, 1, 0x20, 0];
        mem.put(0x2001_4000, &words);
        assert!(execute_pushbuffer(
            &mut mem,
            &mut PushState::new(),
            0x2001_4000,
            (words.len() * 4) as u32
        ));
        // NvNotification.status lives at +0xe; write_bytes writes the last
        // dword (info16 + status) as one zero word at +0xc.
        assert_eq!(mem.written(0x1_0000_0020), Some(0));
        assert_eq!(mem.written(0x1_0000_002c), Some(0));
    }

    #[test]
    fn non_increment_body_is_skipped_to_the_semaphore() {
        let mut mem = Mem::new();
        let words = [
            0x2001_2000,
            0xa0c0,
            0x6003_206d,
            0x11,
            0x22,
            0x33,
            0x2004_26c0,
            0x2,
            0x2fff0,
            0x26,
            0,
        ];
        mem.put(0x2001_4100, &words);
        assert!(execute_pushbuffer(
            &mut mem,
            &mut PushState::new(),
            0x2001_4100,
            (words.len() * 4) as u32
        ));
        assert_eq!(mem.written(0x2000_2fff0), Some(0x26));
    }

    #[test]
    fn subdevice_mask_controls_and_end_segment_are_decoded() {
        let mut mem = Mem::new();
        let words = [
            0x0000_0000, // NOP
            0x0001_fff0, // SET_SUBDEVICE_MASK
            0x2001_2000,
            0xa0c0,
            0x0002_fff0, // STORE_SUBDEVICE_MASK
            0x0003_fff0, // USE_SUBDEVICE_MASK
            0x2004_26c0,
            1,
            0x0040_eba0,
            5,
            0x1000_f010,
            0xe000_0000, // END_PB_SEGMENT
            0x4000_0000, // invalid normally, must not be decoded after END
        ];
        mem.put(0x2001_4000, &words);
        assert!(execute_pushbuffer(
            &mut mem,
            &mut PushState::new(),
            0x2001_4000,
            (words.len() * 4) as u32
        ));
        assert_eq!(mem.written(0x1_0040_eba0), Some(5));
    }

    #[test]
    fn reserved_bit12_does_not_change_the_method_address() {
        let mut mem = Mem::new();
        let words = [
            0x2001_2000,
            0xa0c0,
            0x2001_3041, // 0x104 with reserved bit 12 set
            0x1,
            0x2001_3042, // 0x108 with reserved bit 12 set
            0x20,
            0x2001_3043, // 0x10c with reserved bit 12 set
            0,
        ];
        mem.put(0x2001_4000, &words);
        assert!(execute_pushbuffer(
            &mut mem,
            &mut PushState::new(),
            0x2001_4000,
            (words.len() * 4) as u32
        ));
        assert_eq!(mem.written(0x1_0000_0020), Some(0));
    }

    #[test]
    fn method_body_continues_in_the_next_pushbuffer_segment() {
        let mut mem = Mem::new();
        let first = [0x2001_2000, 0xa0c0, 0x2004_26c0];
        let body = [0x1, 0x0040_eba0, 0x5, 0x1000_f010];
        mem.put(0x2001_4000, &first);
        mem.put(0x2001_5000, &body);
        let mut state = PushState::new();
        assert!(execute_pushbuffer(
            &mut mem,
            &mut state,
            0x2001_4000,
            (first.len() * 4) as u32
        ));
        assert_eq!(state.pending_count, 4);
        assert!(execute_pushbuffer(
            &mut mem,
            &mut state,
            0x2001_5000,
            (body.len() * 4) as u32
        ));
        assert_eq!(state.pending_count, 0);
        assert_eq!(mem.written(0x1_0040_eba0), Some(5));
    }

    #[test]
    fn host_semaphore_release_writes_payload() {
        let mut mem = Mem::new();
        let words = [
            0x2004_2004, // A06F_SEMAPHOREA..D on subchannel 1
            0x1,
            0x0040_8010,
            0x1,
            0x0110_0002, // OPERATION_RELEASE
        ];
        mem.put(0x2001_4000, &words);
        assert!(execute_pushbuffer(
            &mut mem,
            &mut PushState::new(),
            0x2001_4000,
            (words.len() * 4) as u32
        ));
        assert_eq!(mem.written(0x1_0040_8010), Some(1));
    }

    #[test]
    fn host_non_stall_interrupt_method_is_reported() {
        let mut mem = Mem::new();
        mem.put(0x2001_4000, &[0x8000_0008, 0x2001_0008, 0]);
        assert!(execute_pushbuffer(
            &mut mem,
            &mut PushState::new(),
            0x2001_4000,
            12
        ));
        assert_eq!(mem.nonstall, 2);
    }
}
