#!/usr/bin/env python3
"""Compiled-C and source checks for GT216 VBIOS/IED parsing and GT214 S3 resume."""

from pathlib import Path
import os
import re
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
MODESET = ROOT / "kernel-open/nvidia-modeset/nvidia_rs_modeset.c"


def extract_function(source: str, signature: str) -> str:
    start = source.find(signature)
    while start != -1:
        open_brace = source.find("{", start)
        close_paren = source.find(")", start)
        if close_paren != -1 and source[close_paren + 1 : open_brace].strip() == "":
            depth = 0
            for i in range(open_brace, len(source)):
                if source[i] == "{":
                    depth += 1
                elif source[i] == "}":
                    depth -= 1
                    if depth == 0:
                        return source[start : i + 2]
            raise AssertionError(signature)
        start = source.find(signature, start + 1)
    raise AssertionError(signature)


def cc_cmd():
    return shlex.split(os.environ.get("CC", "cc")) or ["cc"]


VBIOS_HARNESS = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
#define __iomem
#define pr_info(...) ((void)0)
#define pr_warn(...) ((void)0)
#define pr_info_ratelimited(...) ((void)0)
#define pr_warn_ratelimited(...) ((void)0)
#define ffs(x) __builtin_ffs(x)
#define mdelay(ms) ((void)(ms))
#define udelay(us) ((void)(us))

static u8 fake_mmio[0x700000U];

static inline u32 readl(const void __iomem *p)
{
    u32 v;
    memcpy(&v, p, sizeof(v));
    return v;
}
static inline void writel(u32 v, void __iomem *p)
{
    memcpy(p, &v, sizeof(v));
}
static inline u8 readb(const void __iomem *p)
{
    return *(const u8 *)p;
}
static inline void writeb(u8 v, void __iomem *p)
{
    *(u8 *)p = v;
}
static inline u32 mmio32(u32 off)
{
    return readl(fake_mmio + off);
}

#include "gt216_vbios_rom.h"

__vBIOS_PARSER__
__vBIOS_DCB__

int main(void)
{
    struct kep_vbios_ctx c;
    struct kvb_dcb_out out;
    u8 hdr = 0, cnt = 0;
    u16 outp, cmp[2];

    memset(fake_mmio, 0, sizeof(fake_mmio));
    assert(kvb_bios_init(&c, gt216_vbios_rom, sizeof(gt216_vbios_rom),
                         fake_mmio, true) == 0);
    assert(c.script_table == 0xb9f6U);
    assert(c.macro_table == 0xba08U);
    assert(c.cond_table == 0xba20U);
    assert(c.io_cond_table == 0xbb34U);
    assert(c.xlat_table == 0xbb7aU);
    assert(c.ramcfg_count == 8U);

    assert(kvb_dcb_count(&c) == 16U);
    assert(kvb_dcb_out_parse(&c, 0U, &out));
    assert(out.type == 3U);
    assert(out.or_raw == 1U && out.or_idx == 0U);
    assert(out.heads == 1U && out.link == 3U);
    assert(out.connector == 0U && out.conn_type == 0x40U);
    assert(out.hasht == 3U && out.hashm == 0x1c1U);

    /* IEDT lookup uses the single-link mask bit, while the LVDS panel is
     * dual-link 24bpp (flags 3) and 119 MHz picks OnInt2 script 0xc0ff. */
    outp = kvb_disp_outp_match(&c, out.hasht, 0x141U, &hdr, &cnt);
    assert(outp == 0xc233U);
    assert(hdr == 12U && cnt == 4U);
    assert(kvb_rd16(&c, outp + 6U) == 0xc1daU);
    assert(kvb_rd16(&c, outp + 8U) == 0xc1ebU);
    assert(kvb_rd16(&c, outp + 10U) == 0U);

    assert(kvb_ocfg_match(&c, outp, hdr, cnt, 0U, 3U, cmp) == 0xc251U);
    assert(cmp[0] == 0xc26fU && cmp[1] == 0xc277U);
    assert(kvb_oclk_match(&c, cmp[0], 119000U) == 0xc0ffU);
    assert(kvb_oclk_match(&c, cmp[1], 119000U) == 0xc1d5U);

    assert(kvb_ocfg_match(&c, outp, hdr, cnt, 0U, 2U, cmp) == 0xc24bU);
    assert(kvb_oclk_match(&c, cmp[0], 119000U) == 0xc0deU);

    c.head = 0U;
    c.or_idx = out.or_idx;
    c.link = out.link;
    c.conn_type = out.conn_type;
    kvb_run_script(&c, 0xc1daU);
    assert(mmio32(0x61c040U) == 0x7f8b0000U);
    assert(mmio32(0x61c044U) == 0x5f8a0000U);
    assert(mmio32(0x61c04cU) == 0x18a41021U);
    assert(mmio32(0x61c030U) == 0x0000c000U);

    memset(fake_mmio, 0, sizeof(fake_mmio));
    kvb_run_script(&c, 0xc0ffU);
    assert(mmio32(0x61c00cU) == 0x06060200U);
    assert(mmio32(0x61c010U) == 0x0003000aU);
    assert(mmio32(0x61c014U) == 0x00200000U);
    assert(mmio32(0x61c018U) == 0x000fc888U);
    assert(mmio32(0x61c01cU) == 0x0001c800U);
    assert(mmio32(0x61c118U) == 0x12121212U);
    assert(mmio32(0x61c198U) == 0x12121212U);
    return 0;
}
"""

RESUME_HARNESS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
#define __iomem
#define wmb() __asm__ volatile("" ::: "memory")
#define NV_GT214_RESUME_REG_COUNT 11U

struct nv_rs_kms_device {
    struct { u64 bar0_phys; } caps;
    u32 gt_resume_regs[NV_GT214_RESUME_REG_COUNT];
    bool gt_resume_regs_valid;
};

static u8 fake_mmio[0x700000U];

static void __iomem *ioremap(u64 addr, unsigned long size)
{
    (void)addr;
    (void)size;
    return fake_mmio;
}
static void iounmap(void __iomem *p)
{
    (void)p;
}
static inline u32 readl(const void __iomem *p)
{
    u32 v;
    memcpy(&v, p, sizeof(v));
    return v;
}
static inline void writel(u32 v, void __iomem *p)
{
    memcpy(p, &v, sizeof(v));
}

__resume_regs_array__
__resume_save__
__resume_restore__

int main(void)
{
    struct nv_rs_kms_device dev;
    u32 i;

    memset(&dev, 0, sizeof(dev));
    memset(fake_mmio, 0, sizeof(fake_mmio));
    for (i = 0; i < NV_GT214_RESUME_REG_COUNT; i++)
        writel(0x10000000U + i * 0x1000U, fake_mmio + gt214_resume_regs[i]);
    /* The bitmap's LVDS panel/backlight-enable GPIO bit must survive. */
    writel(0x00180100U, fake_mmio + 0x00e100U);

    dev.caps.bar0_phys = 0x02000000ULL;
    kms_gt214_save_resume_regs(&dev);
    assert(dev.gt_resume_regs_valid);
    assert(dev.gt_resume_regs[1] == 0x00180100U);

    writel(0x00080100U, fake_mmio + 0x00e100U);
    writel(0x00000804U, fake_mmio + 0x009200U);
    writel(0x00000400U, fake_mmio + 0x0061c084U);
    kms_gt214_restore_resume_regs(&dev);
    assert(readl(fake_mmio + 0x00e100U) == 0x00180100U);
    assert(readl(fake_mmio + 0x00e100U) & 0x00100000U);
    assert(readl(fake_mmio + 0x009200U) == 0x10000000U);
    assert(readl(fake_mmio + 0x0061c084U) == 0x1000a000U);

    dev.gt_resume_regs_valid = false;
    writel(0xdeadbeefU, fake_mmio + 0x00e100U);
    kms_gt214_restore_resume_regs(&dev);
    assert(readl(fake_mmio + 0x00e100U) == 0xdeadbeefU);
    return 0;
}
"""


class TestModesetGt216S3(unittest.TestCase):
    def test_gt216_vbios_and_dcb_parser(self) -> None:
        source = MODESET.read_text(encoding="utf-8")
        parser = source[
            source.index("struct kep_vbios_ctx {") : source.index(
                "static void kep_vbios_display_init("
            )
        ]
        dcb = source[
            source.index("struct kvb_dcb_out {") : source.index(
                "static void kvb_run_dcb_output_scripts("
            )
        ]
        code = (
            VBIOS_HARNESS
            .replace("__vBIOS_PARSER__", parser)
            .replace("__vBIOS_DCB__", dcb)
        )
        with tempfile.TemporaryDirectory() as tmp:
            cfile = Path(tmp) / "vbios.c"
            exe = Path(tmp) / "vbios"
            cfile.write_text(code, encoding="utf-8")
            subprocess.run(
                cc_cmd()
                + [
                    "-std=gnu11",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-I",
                    str(MODESET.parent),
                    "-o",
                    str(exe),
                    str(cfile),
                ],
                check=True,
            )
            subprocess.run([str(exe)], check=True, timeout=15)

    def test_gt214_resume_registers_and_order(self) -> None:
        source = MODESET.read_text(encoding="utf-8")
        self.assertRegex(source, r"#define NV_GT214_LVDS_PCLK_KHZ\s+119000U")
        self.assertRegex(source, r"#define NV_GT214_LVDS_IED_FLAGS\s+0x03U")
        self.assertNotIn("gt_snapshot_mask", source)

        regs_match = re.search(
            r"static const u32 gt214_resume_regs\[[^\]]+\] = \{.*?\n\};",
            source,
            re.S,
        )
        self.assertIsNotNone(regs_match)
        regs_array = regs_match.group(0)
        self.assertIn("0x00e100U", regs_array)

        code = (
            RESUME_HARNESS
            .replace("__resume_regs_array__", regs_array)
            .replace(
                "__resume_save__",
                extract_function(source, "static void kms_gt214_save_resume_regs("),
            )
            .replace(
                "__resume_restore__",
                extract_function(source, "static void kms_gt214_restore_resume_regs("),
            )
        )
        with tempfile.TemporaryDirectory() as tmp:
            cfile = Path(tmp) / "resume.c"
            exe = Path(tmp) / "resume"
            cfile.write_text(code, encoding="utf-8")
            subprocess.run(
                cc_cmd()
                + ["-std=gnu11", "-Wall", "-Wextra", "-Werror", "-o", str(exe), str(cfile)],
                check=True,
            )
            subprocess.run([str(exe)], check=True, timeout=15)

        suspend = extract_function(source, "static void nv_rs_ms_cb_suspend(")
        resume = extract_function(source, "static void nv_rs_ms_cb_resume(")
        service = extract_function(source, "static bool kms_gt214_service(")
        self.assertLess(
            suspend.index("kms_gt214_save_resume_regs(dev);"),
            suspend.index("kms_gt214_teardown(dev, true);"),
        )
        self.assertIn("NV_GT216_MBP62_SUBSYSTEM_ID  0x00c7106bU", source)
        self.assertIn("NV_GK107_MBP113_SUBSYSTEM_ID 0x0135106bU", source)
        self.assertIn("kms_board_subsystem_is(dev, NV_GT216_MBP62_SUBSYSTEM_ID)", resume)
        self.assertIn("kms_board_subsystem_is(dev, NV_GK107_MBP113_SUBSYSTEM_ID)", resume)
        self.assertLess(
            resume.index("gt216_vbios_display_init(dev);"),
            resume.index("kms_gt214_restore_resume_regs(dev);"),
        )
        self.assertLess(
            resume.index("kms_gt214_restore_resume_regs(dev);"),
            resume.index("kms_gt214_init(dev)"),
        )
        self.assertIn("gt216_run_ied_script(dev, true, 0U);", service)
        self.assertLess(
            service.index("gt216_run_ied_script(dev, true, 0U);"),
            service.index("NV_GT214_SOR_CLOCK(head)"),
        )


if __name__ == "__main__":
    unittest.main()
