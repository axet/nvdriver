#!/bin/sh
# Detached Kepler (GK107M) probe #5 — post-rebase regression of the B1 verify-only step.
# Same read-only pattern as probes #1-#3: PCI unbind/bind, module load/unload,
# one first-open. The driver refuses at -EOPNOTSUPP; with hardware_inventory=1
# it logs the Kepler register table. B1.10/B1.11 (evidence/kepler-470/REA.md)
# showed 470 never writes PMC_ENABLE (0x200) or the INTR_ENABLE pair
# (0x140/0x144) on GK107, so this probe records what devinit left behind and
# nothing here writes those registers. Writes only: PCI unbind/bind, module
# load/unload.
BDF=0000:01:00.0
DRV=/sys/bus/pci/drivers
DEV=/sys/bus/pci/devices/$BDF
KO=/root/nvidia_rs_test5.ko
LOG=/root/kepler5.log

exec >>"$LOG" 2>&1
echo "================ $(date -Is) start ================"
echo "--- preflight ---"
echo "taint=$(cat /proc/sys/kernel/tainted)"
echo -n "driver: "; basename "$(readlink -f "$DEV/driver" 2>/dev/null)" 2>/dev/null || echo none
ps -eo stat,comm | grep -E '^D.*(nv_open_q|nvidia)' && { echo "STOP: D-state"; exit 9; }
systemctl is-active multi-user.target graphical.target
ps -eo comm | grep -E 'gnome-shell|Xwayland|mutter' | grep -v grep || echo "no graphical processes"
lsmod | grep -E "^nvidia_rs" && { echo "STOP: nvidia_rs already loaded"; exit 9; }

echo "--- safety net ---"
# Restore the host's configured values on exit. hung_task_panic is NOT part of
# this machine's standing hardening and must not be left enabled.
ORIG_HUNG_TIMEOUT=$(cat /proc/sys/kernel/hung_task_timeout_secs)
ORIG_HUNG_PANIC=$(cat /proc/sys/kernel/hung_task_panic)
for kv in hung_task_timeout_secs=120 hung_task_panic=1 panic=30 panic_on_oops=1; do
    k=${kv%%=*}; v=${kv#*=}
    if [ -w /proc/sys/kernel/$k ]; then echo "$v" > /proc/sys/kernel/$k; echo "set $k=$(cat /proc/sys/kernel/$k)"; else echo "WARN: /proc/sys/kernel/$k not writable"; fi
done
sync

MARK="KEPLER-LIVE5-$(date +%s)"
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
    lsmod | grep -E "^nvidia_rs|^nouveau"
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

echo "--- B1 verify-only PMC/INTR rules ---"
dmesg | grep -E "inventory (000140|000144|000200) " | tail -6
echo "--- Kepler VRAM sizing notes (expect 4c470009 80000000 / 4c47000a 00000000 = 2 GiB) ---"
dmesg | grep -E "4c470009|4c47000a" | tail -4
