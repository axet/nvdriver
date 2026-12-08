#!/bin/sh
# Detached Kepler (GK107M) probe #6 — B3 (SEC2 presence) plus the B2 verify
# words. Read-only on BAR0, exactly like probes #1-#5: the only writes are PCI
# unbind/bind and module load/unload. New reads this round:
#   * NV_PTOP_DEVICE_INFO(0..63) at 0x22700, the enumeration 470's own
#     `_nv020317rm`/`_nv031811rm` decode into the engine list (class
#     0x28c40800 = SEC2, whose 470 `{base,class}` entry is 0x87000).
#   * FALCON_CPUCTL of every candidate window 0x84100..0x8a100 (stride
#     0x1000), so a SEC2 at a different base cannot hide.
#   * 0x100c80/0x100cac/0x100cb0, the 470 MMU/L2 words B2 listed as the only
#     constant PFB writes (B2 stays verify-only).
# The driver still refuses the first open at -EOPNOTSUPP before any BAR0 write;
# this probe records what devinit left behind.
BDF=0000:01:00.0
DRV=/sys/bus/pci/drivers
DEV=/sys/bus/pci/devices/$BDF
KO=/root/nvidia_rs_test6.ko
LOG=/root/kepler6.log

exec >>"$LOG" 2>&1
echo "================ $(date -Is) start ================"
echo "--- preflight ---"
echo "taint=$(cat /proc/sys/kernel/tainted)"
echo -n "driver: "; basename "$(readlink -f "$DEV/driver" 2>/dev/null)" 2>/dev/null || echo none
ps -eo stat,comm | grep -E '^D.*(nv_open_q|nvidia)' && { echo "STOP: D-state"; exit 9; }
systemctl is-active multi-user.target graphical.target
lsmod | grep -E "^nvidia_rs" && { echo "STOP: nvidia_rs already loaded"; exit 9; }

echo "--- stop graphical session ---"
if [ "$(systemctl is-active graphical.target)" = active ]; then
    systemctl isolate multi-user.target
    i=0
    while [ $i -lt 20 ] && [ "$(systemctl is-active graphical.target)" != inactive ]; do
        sleep 1; i=$((i+1))
    done
    echo "graphical.target now $(systemctl is-active graphical.target) after ${i}s"
fi
# HARD GATE: unbinding nouveau under a live compositor oopses the kernel (see
# reports/incident-2026-12-08-mbp113-probe6-reboot.md). "graphical.target
# inactive" is not enough; the processes must be gone. Never continue on a
# survivor.
i=0
while [ $i -lt 30 ]; do
    ps -eo comm | grep -qE 'gnome-shell|Xwayland|mutter' || break
    sleep 1; i=$((i+1))
done
if ps -eo comm | grep -qE 'gnome-shell|Xwayland|mutter'; then
    ps -eo pid,stat,comm | grep -E 'gnome-shell|Xwayland|mutter'
    echo "STOP: graphical session still alive after ${i}s; not touching nouveau"
    systemctl start graphical.target 2>/dev/null || true
    exit 8
fi
echo "graphical processes gone after ${i}s"

echo "--- safety net ---"
# hung_task_panic is NOT part of this machine's standing hardening; restore on exit.
ORIG_HUNG_TIMEOUT=$(cat /proc/sys/kernel/hung_task_timeout_secs)
ORIG_HUNG_PANIC=$(cat /proc/sys/kernel/hung_task_panic)
for kv in hung_task_timeout_secs=120 hung_task_panic=1 panic=30 panic_on_oops=1; do
    k=${kv%%=*}; v=${kv#*=}
    if [ -w /proc/sys/kernel/$k ]; then echo "$v" > /proc/sys/kernel/$k; echo "set $k=$(cat /proc/sys/kernel/$k)"; else echo "WARN: /proc/sys/kernel/$k not writable"; fi
done
sync

MARK="KEPLER-LIVE6-$(date +%s)"
echo "$MARK" > /dev/kmsg

cleanup() {
    echo "--- cleanup $(date -Is) ---"
    echo "$BDF" > "$DRV/nvidia_rs/unbind" 2>/dev/null || true
    rmmod nvidia_rs 2>/dev/null || true
    echo "$BDF" > "$DRV/nouveau/bind" 2>/dev/null || echo "nouveau-rebind-failed"
    udevadm control --start-exec-queue 2>/dev/null || true
    echo "$ORIG_HUNG_TIMEOUT" > /proc/sys/kernel/hung_task_timeout_secs 2>/dev/null || true
    echo "$ORIG_HUNG_PANIC" > /proc/sys/kernel/hung_task_panic 2>/dev/null || true
    sleep 1
    echo -n "final driver: "; basename "$(readlink -f "$DEV/driver" 2>/dev/null)" 2>/dev/null || echo none
    systemctl start graphical.target 2>/dev/null || true
    sleep 2
    echo "graphical.target after restore: $(systemctl is-active graphical.target)"
    lsmod | grep -E "^nvidia_rs|^nouveau"
    echo "-- post: taint=$(cat /proc/sys/kernel/tainted)"
    ps -eo stat,comm | grep -E '^D' | grep -v grep || echo "no D-state tasks"
    echo "================ $(date -Is) end ================"
}
trap cleanup EXIT INT TERM

udevadm control --stop-exec-queue 2>/dev/null || true

echo "--- insmod $(date -Is) ---"
insmod "$KO" pci_target="$BDF" driver_version=580.178.04 bringup=0 runtime_engines=0 hardware_inventory=1 open_trace=1
rc=$?; echo "insmod rc=$rc"; [ $rc -eq 0 ] || exit 3
ls -l /dev/nvidia-rs-* 2>&1

echo "--- unbind nouveau $(date -Is) ---"
echo "$BDF" > "$DRV/nouveau/unbind"
rc=$?; echo "unbind rc=$rc"; [ $rc -eq 0 ] || exit 2
echo -n "driver now: "; basename "$(readlink -f "$DEV/driver" 2>/dev/null)" 2>/dev/null || echo none

echo "--- bind nvidia_rs $(date -Is) ---"
echo "$BDF" > "$DRV/nvidia_rs/bind"
echo "bind rc=$?"
echo -n "driver now: "; basename "$(readlink -f "$DEV/driver" 2>/dev/null)" 2>/dev/null || echo none

echo "--- first open, expect errno 95 $(date -Is) ---"
timeout 20 python3 - "$BDF" <<'PY'
import errno, os, sys
path = f"/dev/nvidia-rs-{sys.argv[1]}"
try:
    fd = os.open(path, os.O_RDWR); os.close(fd); print("open returned 0")
except OSError as exc:
    print(f"open errno={exc.errno} ({errno.errorcode.get(exc.errno,'?')}: {exc.strerror})")
PY
echo "open rc=$?"

echo "--- dmesg since marker ---"
dmesg | sed -n "/$MARK/,\$p"
