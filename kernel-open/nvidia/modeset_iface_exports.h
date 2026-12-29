/* SPDX-License-Identifier: MIT */
#ifndef NV_RS_MODESET_IFACE_EXPORTS_H
#define NV_RS_MODESET_IFACE_EXPORTS_H

#include <linux/types.h>

/* Records whether the last teardown/reset of `gpu_id` proved the GPU stopped writing to
 * parked modeset DMA buffers. False if the verdict table is full. */
bool nv_rs_modeset_dma_note_gpu_quiescence(u32 gpu_id, bool quiesced);
int nv_rs_modeset_set_bus_master(u32 gpu_id, bool enable);
/* Raise the PCI device streaming DMA mask to the GPU's default width before DRM/PRIME maps
 * imported dma-buf pages, so Linux does not bounce them through swiotlb. */
void nv_rs_modeset_ensure_default_dma(u32 gpu_id);

#endif
