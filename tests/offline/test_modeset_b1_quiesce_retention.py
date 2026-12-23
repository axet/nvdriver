#!/usr/bin/env python3
"""Compiled-C and source checks for failure-aware Kepler B1 retention (task 05)."""

from pathlib import Path
import os
import re
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
MODESET = ROOT / "kernel-open/nvidia-modeset/nvidia_rs_modeset.c"
DRM = ROOT / "kernel-open/nvidia-drm/nvidia_rs_drm.c"
ABI = ROOT / "kernel-open/nvidia-modeset/nv_rs_kms_abi.h"


def extract_function(source: str, signature: str) -> str:
    start = source.index(signature)
    open_brace = source.index("{", start)
    # Skip a forward declaration rather than extracting the following definition.
    semi = source.find(";", start, open_brace)
    if semi >= 0:
        start = source.index(signature, semi + 1)
        open_brace = source.index("{", start)
    depth = 0
    for i in range(open_brace, len(source)):
        if source[i] == "{":
            depth += 1
        elif source[i] == "}":
            depth -= 1
            if depth == 0:
                return source[start:i + 2]
    raise AssertionError(signature)


def cc_cmd():
    return shlex.split(os.environ.get("CC", "cc")) or ["cc"]


HARNESS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
struct list_head { struct list_head *next, *prev; };
struct mutex { int locked; };
#define LIST_HEAD_INIT(name) { &(name), &(name) }
#define LIST_HEAD(name) struct list_head name = LIST_HEAD_INIT(name)
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define list_entry(ptr, type, member) container_of(ptr, type, member)
#define list_first_entry(head, type, member) list_entry((head)->next, type, member)
#define list_next_entry(pos, member) list_entry((pos)->member.next, __typeof__(*(pos)), member)
#define list_for_each_entry(pos, head, member) \
    for (pos = list_first_entry((head), __typeof__(*pos), member); \
         &pos->member != (head); pos = list_next_entry(pos, member))
static void INIT_LIST_HEAD(struct list_head *l) { l->next = l; l->prev = l; }
static bool list_empty(const struct list_head *l) { return l->next == l; }
static void list_add_tail(struct list_head *n, struct list_head *h) {
    struct list_head *p = h->prev;
    n->prev = p; n->next = h; p->next = n; h->prev = n;
}
static void list_del_init(struct list_head *e) {
    e->prev->next = e->next; e->next->prev = e->prev; INIT_LIST_HEAD(e);
}
static unsigned int list_count(const struct list_head *h) {
    unsigned int n = 0; const struct list_head *p;
    for (p = h->next; p != h; p = p->next) n++;
    return n;
}
static inline void mutex_init(struct mutex *m) { m->locked = 0; }
static inline void mutex_lock(struct mutex *m) { assert(!m->locked); m->locked = 1; }
static inline void mutex_unlock(struct mutex *m) { assert(m->locked); m->locked = 0; }
#define kfree free
static unsigned int destroy_calls, vram_free_calls;
static bool fail_vram_free;
static u64 freed_tokens[8];
static void kms_destroy_mem_entry_sync(void *e) { (void)e; destroy_calls++; }
static int nv_rs_modeset_vram_free(u32 gpu_id, u64 token) {
    (void)gpu_id;
    if (fail_vram_free)
        return 0;
    assert(vram_free_calls < 8);
    freed_tokens[vram_free_calls++] = token;
    return 1;
}

struct nv_rs_kms_memory { u64 vram_token; };
struct nv_rs_kms_mem_entry {
    struct list_head link;
    struct nv_rs_kms_memory mem;
    bool vram_retained;
    u32 retained_gpu;
};
struct nv_rs_kms_device { u32 gpu_id; };

static LIST_HEAD(nv_rs_kep_retained_mem_list);
static struct mutex nv_rs_kep_retained_mem_lock;

__include_retain__
__include_process__

static struct nv_rs_kms_device dev_a = { .gpu_id = 1 };
static struct nv_rs_kms_device dev_b = { .gpu_id = 2 };

static struct nv_rs_kms_mem_entry *make(u32 gpu, u64 token)
{
    struct nv_rs_kms_device *d = gpu == 1 ? &dev_a : &dev_b;
    struct nv_rs_kms_mem_entry *e = calloc(1, sizeof(*e));
    assert(e);
    INIT_LIST_HEAD(&e->link);
    e->mem.vram_token = token;
    kms_retain_vidmem_entry(d, e);
    return e;
}

int main(void)
{
    struct nv_rs_kms_mem_entry *a1, *a2, *b;
    mutex_init(&nv_rs_kep_retained_mem_lock);
    a1 = make(1, 0x100);
    a2 = make(1, 0x200);
    b = make(2, 0x300);
    assert(a1 && a2 && b);
    assert(list_count(&nv_rs_kep_retained_mem_list) == 3);

    /* An unconfirmed token hand-back must leave the entry retained. */
    fail_vram_free = true;
    kms_kepler_retained_mem_process(1);
    assert(vram_free_calls == 0 && destroy_calls == 0);
    assert(list_count(&nv_rs_kep_retained_mem_list) == 3);
    assert(a1->mem.vram_token == 0x100);

    fail_vram_free = false;
    kms_kepler_retained_mem_process(1);
    assert(vram_free_calls == 2 && destroy_calls == 2);
    assert((freed_tokens[0] == 0x100 && freed_tokens[1] == 0x200) ||
           (freed_tokens[0] == 0x200 && freed_tokens[1] == 0x100));
    assert(list_count(&nv_rs_kep_retained_mem_list) == 1);
    assert(b->vram_retained && b->mem.vram_token == 0x300);

    kms_kepler_retained_mem_process(1);
    assert(vram_free_calls == 2 && destroy_calls == 2);
    kms_kepler_retained_mem_process(2);
    assert(vram_free_calls == 3 && destroy_calls == 3);
    assert(list_empty(&nv_rs_kep_retained_mem_list));

    puts("ok");
    return 0;
}
"""


class TestB1QuiesceRetention(unittest.TestCase):
    def test_retained_video_memory_outlives_device(self):
        source = MODESET.read_text()
        code = HARNESS.replace("__include_retain__", extract_function(source, "static void kms_retain_vidmem_entry("))
        code = code.replace("__include_process__", extract_function(source, "static void kms_kepler_retained_mem_process("))
        with tempfile.TemporaryDirectory() as d:
            cfile = Path(d) / "test.c"
            cfile.write_text(code)
            exe = Path(d) / "test"
            subprocess.run(cc_cmd() + ["-Wall", "-Werror", "-O0", "-o", str(exe), str(cfile)], check=True)
            out = subprocess.run([str(exe)], check=True, capture_output=True, text=True)
            self.assertEqual(out.stdout.strip(), "ok")

    def test_close_and_disown_paths_are_failure_aware(self):
        modeset = MODESET.read_text()
        drm = DRM.read_text()
        abi = ABI.read_text()
        self.assertRegex(modeset, r"static bool kms_kepler_b1_quiesce\(")
        self.assertIn("kep_quiesce_confirmed", modeset)
        self.assertIn("kms_retain_vidmem_entry(dev, entry)", modeset)
        self.assertIn("if (entry->vram_retained)\n\t\treturn;", modeset)
        self.assertRegex(modeset, r"static int kms_close_device\(")
        self.assertRegex(modeset, r"return kep_quiesced \? 0 : -EBUSY;")
        self.assertRegex(abi, r"int \(\*close_device\)\(struct nv_rs_kms_device \*dev\);")
        self.assertIn("NV_RS_KMS_ABI_VERSION      5U", abi)
        self.assertRegex(drm, r"close_rc = nv_kms\.close_device\(kms\);")
        self.assertIn("if (close_rc || nv_dev->kms_close_unconfirmed)", drm)
        self.assertIn("nv_rs_drm_retain_unconfirmed(nv_dev)", drm)
        # The unconfirmed-close record must not steal `link`, which still owns
        # the device's place on nv_rs_drm_devices during normal teardown.
        self.assertNotIn("list_add_tail(&nv_dev->link, &nv_rs_drm_unconfirmed_close)", drm)
        # Video memory is held until close confirms; only then is the DRM side
        # reference dropped.
        self.assertIn("if (nv_gem->kms_mem && nv_gem->kms_mem->is_vidmem)", drm)


if __name__ == "__main__":
    unittest.main()
