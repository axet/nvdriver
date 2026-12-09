#!/bin/sh
# Detached Kepler (GK107M) DRM/KMS bring-up probe #8.
#
# Goal: put the clean-room stack on the real GK107M (10de:0fe9, 0000:01:00.0)
# with the software/emulated display path (runtime_engines=0) and record
#   * first-open/attach, display-fuse detection,
#   * /dev/dri/card0 + /dev/fb0 + fbcon takeover,
#   * fb0 userspace mmap write/readback,
#   * live console output reaching the framebuffer (write to /dev/tty0, then
#     count changed pixels in the fb0 mapping),
#   * that the synthetic vblank callback now reaches the DRM device during
#     fbcon takeover (no "vblank wait timed out" warning).
# No Kepler display-engine write path is exercised: the connector is the
# modeset module's virtual DP fallback and kms_hw_commit_head is a no-op while
# has_physical_connectors is false.
#
# Hard-won ordering (2026-12-09 incident, see
# reports/incident-2026-12-09-mbp113-probe7-reboot.md):
#   1. stop the desktop *and* the user session (a bare graphical.target
#      isolate leaves a session behind, and a half-dead session can already
#      have a D-state gnome-shell holding the GPU),
#   2. unbind nouveau while no nvidia_rs module is loaded,
#   3. only then insmod nvidia_rs/modeset/drm.
# Do not reorder 2 and 3. The module that ran first (probe #7) rebooted the
# machine at the nouveau unbind.
#
# Safety:
#   * refuse to touch nouveau unless the desktop and session are gone and no
#     GPU/graphical client is in D state (or still holds /dev/dri); any other
#     D state must clear within 15 s
#   * panic_on_oops=1 + panic=30 + hung_task_panic=1 for the probe, restored
#     on exit
#   * EXIT trap always: unload drm/modeset/nvidia_rs, rebind nouveau, start
#     graphical.target, restore sysctls
BDF=0000:01:00.0
DRV=/sys/bus/pci/drivers
DEV=/sys/bus/pci/devices/$BDF
DIR=/root/kepler-drm
LOG=/root/kepler-drm.log

# `$DEV/driver` disappears when the device is unbound. readlink -f then echoes
# the path itself, which used to print "driver now: driver".
driver_name() {
    if [ -L "$DEV/driver" ]; then
        basename "$(readlink -f "$DEV/driver")"
    else
        echo none
    fi
}

# Every task in uninterruptible sleep, as "pid stat comm".
d_state_tasks() {
    ps -eo pid,stat,comm 2>/dev/null | awk '$2 ~ /^D/ {print $1, $2, $3}'
}

# The 2026-12-08 failure mode was a graphical GPU client still in D state
# (holding /dev/dri) when nouveau was unbound; the kernel oopsed. Refuse on a
# D-state process that is a GPU/graphical client by name, or that still has a
# /dev/dri or /dev/nvidia* descriptor open. A udev worker briefly parked in
# synchronize_rcu_normal is neither, and made the old blanket check fail at
# random.
gpu_d_state() {
    d_state_tasks | awk '{print $3}' |
        grep -qE 'gnome-shell|Xwayland|mutter|gsd-|gnome-remote|gst-plugin|Xorg|nv_open_q|nvidia|nouveau'
}

gpu_fd_in_d() {
    for pid in $(d_state_tasks | awk '{print $1}'); do
        for fd in /proc/"$pid"/fd/*; do
            target=$(readlink "$fd" 2>/dev/null) || continue
            case "$target" in
            /dev/dri/* | /dev/nvidia*)
                echo "pid $pid ($(cat /proc/"$pid"/comm 2>/dev/null)) holds $target"
                break
                ;;
            esac
        done
    done
}

# Transient D states from udev/RCU are permitted; anything that outlives the
# session shutdown is not.
wait_for_no_d_state() {
    i=0
    while [ $i -lt 15 ] && [ -n "$(d_state_tasks)" ]; do
        sleep 1
        i=$((i + 1))
    done
    [ -z "$(d_state_tasks)" ]
}

exec >>"$LOG" 2>&1
echo "================ $(date -Is) start ================"
echo "--- preflight ---"
echo "taint=$(cat /proc/sys/kernel/tainted)"
echo "driver: $(driver_name)"
echo -n "graphical.target: "; systemctl is-active graphical.target
d0=$(d_state_tasks)
[ -n "$d0" ] && echo "D-state tasks at preflight: $d0"
holders=$(gpu_fd_in_d)
if gpu_d_state || [ -n "$holders" ]; then
    echo "STOP: GPU/graphical task in D state before probe; not touching nouveau"
    [ -n "$holders" ] && echo "$holders"
    exit 9
fi
if ! wait_for_no_d_state; then
    echo "STOP: D-state task persisted before probe; not touching nouveau"
    d_state_tasks
    exit 9
fi
for m in nvidia_rs nvidia_rs_modeset nvidia_rs_drm; do
    if lsmod | grep -q "^$m "; then echo "STOP: $m already loaded"; exit 9; fi
done
if [ "$(driver_name)" != nouveau ]; then
    echo "STOP: expected nouveau bound before probe"; exit 9
fi

echo "--- stop desktop and session ---"
systemctl isolate multi-user.target
i=0
while [ $i -lt 20 ] && [ "$(systemctl is-active graphical.target)" != inactive ]; do
    sleep 1; i=$((i+1))
done
echo "graphical.target now $(systemctl is-active graphical.target) after ${i}s"
# graphical.target inactive is not enough: the user manager keeps the compositor
# and its D-state GPU client alive. Stop every non-root user manager, then wait
# for the processes.
for uid in $(loginctl list-sessions --no-legend 2>/dev/null | awk '{print $2}' | sort -u); do
    [ -n "$uid" ] && [ "$uid" != 0 ] || continue
    systemctl stop "user@$uid.service" 2>/dev/null || true
done
i=0
while [ $i -lt 30 ]; do
    ps -eo comm | grep -qE 'gnome-shell|Xwayland|mutter|gsd-|gnome-remote|gst-plugin' || break
    sleep 1; i=$((i+1))
done
if ps -eo pid,stat,comm | grep -E 'gnome-shell|Xwayland|mutter|gsd-|gnome-remote|gst-plugin' | grep -v grep; then
    echo "STOP: graphical session still alive after ${i}s; not touching nouveau"
    systemctl start graphical.target 2>/dev/null || true
    exit 8
fi
echo "graphical processes gone after ${i}s"
if fuser -v /dev/dri/* 2>&1; then
    echo "STOP: something still holds /dev/dri"
    systemctl start graphical.target 2>/dev/null || true
    exit 8
fi
if gpu_d_state || [ -n "$(gpu_fd_in_d)" ]; then
    echo "STOP: GPU client still in D state after stopping the session"
    d_state_tasks
    gpu_fd_in_d
    systemctl start graphical.target 2>/dev/null || true
    exit 8
fi
if ! wait_for_no_d_state; then
    echo "STOP: D-state task persisted while stopping the session"
    d_state_tasks
    systemctl start graphical.target 2>/dev/null || true
    exit 8
fi

echo "--- safety net ---"
ORIG_HUNG_TIMEOUT=$(cat /proc/sys/kernel/hung_task_timeout_secs)
ORIG_HUNG_PANIC=$(cat /proc/sys/kernel/hung_task_panic)
ORIG_PANIC=$(cat /proc/sys/kernel/panic)
ORIG_PANIC_OOPS=$(cat /proc/sys/kernel/panic_on_oops)
for kv in hung_task_timeout_secs=120 hung_task_panic=1 panic=30 panic_on_oops=1; do
    k=${kv%%=*}; v=${kv#*=}
    if [ -w /proc/sys/kernel/$k ]; then echo "$v" > /proc/sys/kernel/$k; echo "set $k=$(cat /proc/sys/kernel/$k)"; else echo "WARN: /proc/sys/kernel/$k not writable"; fi
done
sync

MARK="KEPLER-DRM-$(date +%s)"
echo "$MARK" > /dev/kmsg

cleanup() {
    echo "--- cleanup $(date -Is) ---"
    rmmod nvidia_rs_drm 2>/dev/null || echo "rmmod nvidia_rs_drm failed"
    rmmod nvidia_rs_modeset 2>/dev/null || echo "rmmod nvidia_rs_modeset failed"
    echo "$BDF" > "$DRV/nvidia_rs/unbind" 2>/dev/null || true
    rmmod nvidia_rs 2>/dev/null || echo "rmmod nvidia_rs failed"
    echo "$BDF" > "$DRV/nouveau/bind" 2>/dev/null || echo "nouveau-rebind-failed"
    udevadm control --start-exec-queue 2>/dev/null || true
    echo "$ORIG_HUNG_TIMEOUT" > /proc/sys/kernel/hung_task_timeout_secs 2>/dev/null || true
    echo "$ORIG_HUNG_PANIC" > /proc/sys/kernel/hung_task_panic 2>/dev/null || true
    echo "$ORIG_PANIC" > /proc/sys/kernel/panic 2>/dev/null || true
    echo "$ORIG_PANIC_OOPS" > /proc/sys/kernel/panic_on_oops 2>/dev/null || true
    sleep 1
    echo "final driver: $(driver_name)"
    systemctl start graphical.target 2>/dev/null || true
    sleep 2
    echo "graphical.target after restore: $(systemctl is-active graphical.target)"
    lsmod | grep -E "^nvidia_rs|^nouveau" || true
    echo "-- post: taint=$(cat /proc/sys/kernel/tainted)"
    ps -eo stat,comm | grep -E '^D' | grep -v grep || echo "no D-state tasks"
    echo "================ $(date -Is) end ================"
}
trap cleanup EXIT INT TERM

udevadm control --stop-exec-queue 2>/dev/null || true

echo "--- unbind nouveau first (never with nvidia_rs loaded) $(date -Is) ---"
timeout 60 sh -c "echo $BDF > $DRV/nouveau/unbind"
rc=$?; echo "unbind rc=$rc"; [ $rc -eq 0 ] || exit 2
echo "driver now: $(driver_name)"
i=0
while [ $i -lt 10 ] && [ -e /dev/dri/card0 ]; do sleep 1; i=$((i+1)); done
echo "/proc/fb after unbind: $(cat /proc/fb 2>&1)"
# The module normally stays loaded after the device is unbound; only the
# PCI binding matters. Record it so a real unexpected bind is visible.
if lsmod | grep -q '^nouveau '; then echo "note: nouveau module loaded, device unbound (expected)"; fi

echo "--- insmod nvidia_rs + modeset $(date -Is) ---"
insmod "$DIR/nvidia_rs.ko" pci_target="$BDF" driver_version=580.178.04 runtime_engines=0 open_trace=1
rc=$?; echo "insmod nvidia_rs rc=$rc"; [ $rc -eq 0 ] || exit 3
insmod "$DIR/nvidia_rs_modeset.ko"
rc=$?; echo "insmod nvidia_rs_modeset rc=$rc"; [ $rc -eq 0 ] || exit 3
ls -l /dev/nvidia-rs-* /dev/nvidia-modeset 2>&1

echo "--- insmod nvidia_rs_drm modeset=1 fbdev=1 $(date -Is) ---"
insmod "$DIR/nvidia_rs_drm.ko" modeset=1 fbdev=1
rc=$?; echo "insmod nvidia_rs_drm rc=$rc"
sleep 3

echo "--- results $(date -Is) ---"
echo "driver: $(driver_name)"
echo "/dev/dri:"; ls -l /dev/dri 2>&1
echo "/dev/fb*:"; ls -l /dev/fb* 2>&1
echo "/dev/nvidia*:"; ls -l /dev/nvidia* 2>&1
echo "--- sysfs drm ---"
for f in /sys/class/drm/card*/status /sys/class/drm/card*-*/status /sys/class/graphics/fb0/virtual_size /sys/class/graphics/fb0/name /sys/class/graphics/fb0/modes; do
    [ -e "$f" ] && { printf '%s: ' "$f"; cat "$f"; }
done
echo "--- /proc/fb ---"; cat /proc/fb 2>&1
echo "--- fb0 userspace mmap ---"
python3 - <<'PY' 2>&1 || echo "fb0 mmap test failed"
import fcntl, mmap, os, struct
fd = os.open("/dev/fb0", os.O_RDWR)
fix = bytearray(160); vsc = bytearray(160)
fcntl.ioctl(fd, 0x4602, fix, True)
fcntl.ioctl(fd, 0x4600, vsc, True)
line = struct.unpack_from("I", fix, 48)[0]
slen = struct.unpack_from("I", fix, 24)[0]
xres, yres, xv, yv, xo, yo, bpp = struct.unpack_from("7I", vsc, 0)
print("fix: line_length=%d smem_len=%d" % (line, slen))
print("var: %dx%d bpp=%d" % (xres, yres, bpp))
m = mmap.mmap(fd, slen, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
m[0:16] = bytes(range(16))
print("write+readback:", m[:16].hex())
m.close(); os.close(fd)
print("fb0 userspace OK")
PY
echo "--- console rendering test $(date -Is) ---"
echo "fb0 blank before: $(cat /sys/class/graphics/fb0/blank 2>/dev/null)"
echo 0 > /sys/class/graphics/fb0/blank 2>/dev/null || true
sleep 1
python3 - <<'PY' 2>&1 || echo "console render test failed"
import fcntl, mmap, os, struct, time

fd = os.open("/dev/fb0", os.O_RDWR)
fix = bytearray(160)
fcntl.ioctl(fd, 0x4602, fix, True)
slen = struct.unpack_from("I", fix, 24)[0]
m = mmap.mmap(fd, slen, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)

def snapshot():
    return bytes(m[:slen])

def nonzero(b):
    return len(b) - b.count(0)

before = snapshot()
marker = "KEPLER-CONSOLE-%d" % int(time.time())
try:
    with open("/dev/tty0", "wb") as tty:
        tty.write((marker + "\n").encode())
        tty.flush()
except OSError as e:
    print("tty0 write failed (%s); falling back to /dev/console" % e)
    with open("/dev/console", "wb") as con:
        con.write((marker + "\n").encode())
        con.flush()
time.sleep(1)
after = snapshot()

changed = sum(1 for a, b in zip(before, after) if a != b)
print("console marker: %s" % marker)
print("framebuffer bytes: %d" % slen)
print("nonzero pixels bytes before=%d after=%d" % (nonzero(before), nonzero(after)))
print("changed bytes after console write=%d" % changed)
print("console render %s" % ("OK" if nonzero(before) > 0 and changed > 0 else "FAILED"))
m.close(); os.close(fd)
PY
echo "--- vblank warnings since marker ---"
if dmesg | sed -n "/$MARK/,\$p" | grep -q "vblank wait timed out"; then
    echo "VBLANK-TIMEOUT-PRESENT"
else
    echo "no vblank wait timeout"
fi
echo "--- dmesg since marker ---"
dmesg | sed -n "/$MARK/,\$p"
echo "--- end of probe (cleanup follows) $(date -Is) ---"
