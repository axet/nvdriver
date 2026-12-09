#!/bin/sh
# B9.0b — does the display keep scanning after nouveau unbinds?
#
# Read-only decision experiment for the Kepler real-scanout plan
# (evidence/kepler-470/B9-PLAN.md, B9.0-FINDINGS.md).
#
# With the desktop and the user session stopped, unbind nouveau, then take a
# read-only BAR0 snapshot of the EVO display blocks immediately (and at +2 s /
# +5 s). No module is loaded, no display register is written; the only
# non-read action is re-enabling PCI memory decoding (`$DEV/enable`, cleared by
# the driver's remove path) so sysfs resource0 can be mmapped.
#
# The question it answers:
#   * head control/timing + SOR2 link still live  -> warm handoff (Path A/D)
#   * head/SOR cleared by nouveau_remove          -> cold init (Path B)
#
# Safety: same hard-won gates as gists/kepler_drm_bringup.sh (stop desktop
# AND user session, refuse if any GPU/graphical client is in D state or holds
# /dev/dri), panic_on_oops=1/panic=30/hung_task_panic=1 for the run, and an
# EXIT trap that always rebinds nouveau, restarts graphical.target and
# restores the sysctls.
BDF=0000:01:00.0
DRV=/sys/bus/pci/drivers
DEV=/sys/bus/pci/devices/$BDF
TOOL=/root/kepler_bar0_read.py
OUT=/root/kepler-b9.0b
LOG=/root/kepler-b9.0b.log
RANGES="0x610000:0x610500 0x6101d0:0x610240 0x610800:0x610c00 \
0x612200:0x612400 0x614000:0x614010 0x616000:0x618000 \
0x619400:0x619500 0x6194e0:0x6194f0 0x61a000:0x61a100 \
0x61c000:0x61e000 0x640000:0x641000 0x660000:0x660600 \
0x661000:0x661600 0x665000:0x665600"

driver_name() {
    if [ -L "$DEV/driver" ]; then basename "$(readlink -f "$DEV/driver")"; else echo none; fi
}
d_state_tasks() { ps -eo pid,stat,comm 2>/dev/null | awk '$2 ~ /^D/ {print $1, $2, $3}'; }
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
                echo "pid $pid ($(cat /proc/"$pid"/comm 2>/dev/null)) holds $target"; break ;;
            esac
        done
    done
}
wait_for_no_d_state() {
    i=0
    while [ $i -lt 15 ] && [ -n "$(d_state_tasks)" ]; do sleep 1; i=$((i + 1)); done
    [ -z "$(d_state_tasks)" ]
}

# A D-state task is dangerous here if it sits inside a GPU driver stack. The
# host's i915 runtime-PM kworker spontaneously parks in hsw_enable_pc8 (the
# known, unrelated PC8 WARN), and udev workers park briefly in
# synchronize_rcu_normal; neither can hold nouveau. A nouveau/nvkm/nvidia
# frame, or a non-worker task, still stops the run.
drop_d_state() {
    for pid in $(d_state_tasks | awk '{print $1}'); do
        comm=$(cat /proc/"$pid"/comm 2>/dev/null)
        stack=$(cat /proc/"$pid"/stack 2>/dev/null)
        case "$comm" in
        kworker*|udev-worker|'(udev-worker)') ;;
        *) echo "kernel task $pid ($comm) in D state"; return 1 ;;
        esac
        case "$stack" in
        *nouveau*|*nvkm*|*nv50*|*gf119*|*nv_open_q*|*nvidia*)
            echo "task $pid ($comm) in D state inside a GPU stack"; return 1 ;;
        esac
    done
    return 0
}

exec >>"$LOG" 2>&1
echo "================ $(date -Is) B9.0b start ================"
echo "--- preflight ---"
echo "taint=$(cat /proc/sys/kernel/tainted)"
echo "driver: $(driver_name)"
echo -n "graphical.target: "; systemctl is-active graphical.target
d0=$(d_state_tasks); [ -n "$d0" ] && echo "D-state at preflight: $d0"
holders=$(gpu_fd_in_d)
if gpu_d_state || [ -n "$holders" ]; then
    echo "STOP: GPU/graphical task in D state before probe"; [ -n "$holders" ] && echo "$holders"; exit 9
fi
if ! wait_for_no_d_state; then
    if drop_d_state; then
        echo "note: tolerating non-GPU D tasks: $(d_state_tasks)"
    else
        echo "STOP: D-state persisted before probe"; d_state_tasks; exit 9
    fi
fi
for m in nvidia_rs nvidia_rs_modeset nvidia_rs_drm; do
    lsmod | grep -q "^$m " && { echo "STOP: $m already loaded"; exit 9; }
done
[ "$(driver_name)" = nouveau ] || { echo "STOP: expected nouveau bound"; exit 9; }
[ -r "$TOOL" ] || { echo "STOP: $TOOL missing"; exit 9; }
mkdir -p "$OUT"

echo "--- stop desktop and session ---"
systemctl isolate multi-user.target
i=0
while [ $i -lt 20 ] && [ "$(systemctl is-active graphical.target)" != inactive ]; do sleep 1; i=$((i+1)); done
echo "graphical.target now $(systemctl is-active graphical.target) after ${i}s"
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
    echo "STOP: graphical session alive after ${i}s"; systemctl start graphical.target 2>/dev/null || true; exit 8
fi
echo "graphical processes gone after ${i}s"
if fuser -v /dev/dri/* 2>&1; then
    echo "STOP: something still holds /dev/dri"; systemctl start graphical.target 2>/dev/null || true; exit 8
fi
if gpu_d_state || [ -n "$(gpu_fd_in_d)" ]; then
    echo "STOP: GPU client still in D state after stopping session"; d_state_tasks; gpu_fd_in_d
    systemctl start graphical.target 2>/dev/null || true; exit 8
fi
if ! wait_for_no_d_state; then
    if drop_d_state; then
        echo "note: tolerating non-GPU D tasks after session stop: $(d_state_tasks)"
    else
        echo "STOP: D-state persisted while stopping session"; d_state_tasks
        systemctl start graphical.target 2>/dev/null || true; exit 8
    fi
fi

echo "--- safety net ---"
ORIG_HUNG_TIMEOUT=$(cat /proc/sys/kernel/hung_task_timeout_secs)
ORIG_HUNG_PANIC=$(cat /proc/sys/kernel/hung_task_panic)
ORIG_PANIC=$(cat /proc/sys/kernel/panic)
ORIG_PANIC_OOPS=$(cat /proc/sys/kernel/panic_on_oops)
for kv in hung_task_timeout_secs=120 hung_task_panic=1 panic=30 panic_on_oops=1; do
    k=${kv%%=*}; v=${kv#*=}
    [ -w /proc/sys/kernel/$k ] && { echo "$v" > /proc/sys/kernel/$k; echo "set $k=$(cat /proc/sys/kernel/$k)"; }
done
sync
MARK="KEPLER-B90B-$(date +%s)"
echo "$MARK" > /dev/kmsg

cleanup() {
    echo "--- cleanup $(date -Is) ---"
    [ -w "$DEV/enable" ] && echo 0 > "$DEV/enable" 2>/dev/null || true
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
    for f in /sys/class/drm/card0-eDP-1/status /sys/class/drm/card0-eDP-1/enabled; do
        [ -e "$f" ] && { printf '%s: ' "$f"; cat "$f"; }
    done
    echo "-- post: taint=$(cat /proc/sys/kernel/tainted)"
    ps -eo stat,comm | grep -E '^D' | grep -v grep || echo "no D-state tasks"
    echo "================ $(date -Is) end ================"
}
trap cleanup EXIT INT TERM
udevadm control --stop-exec-queue 2>/dev/null || true

echo "--- unbind nouveau (no module loaded yet) $(date -Is) ---"
timeout 60 sh -c "echo $BDF > $DRV/nouveau/unbind"
rc=$?; echo "unbind rc=$rc"; [ $rc -eq 0 ] || exit 2
echo "driver now: $(driver_name)"
echo "/proc/fb after unbind: $(cat /proc/fb 2>&1)"

# nouveau's remove path clears PCI memory decoding; re-enable it purely so the
# read-only BAR0 mapping works. This is not a GPU reset and writes no BAR.
if [ -w "$DEV/enable" ]; then
    echo 1 > "$DEV/enable" 2>/dev/null && echo "pci enable=1 ok" || echo "pci enable=1 failed"
fi

dump() {
    tag=$1
    f="$OUT/$tag.txt"
    python3 "$TOOL" "$BDF" $RANGES > "$f" 2>"$OUT/$tag.err"
    rc=$?
    echo "dump[$tag] rc=$rc lines=$(wc -l < "$f") sha256=$(sha256sum "$f" | cut -d' ' -f1)"
    [ -s "$OUT/$tag.err" ] && sed 's/^/  err: /' "$OUT/$tag.err"
}

echo "--- post-unbind dumps $(date -Is) ---"
dump now
sleep 2; dump 2s
sleep 3; dump 5s
echo "--- key registers after unbind ---"
python3 - "$OUT/now.txt" <<'PY'
import sys
regs={}
for line in open(sys.argv[1]):
    if line.startswith('#') or not line.strip(): continue
    p=line.split(); b=int(p[0],16)
    for i,v in enumerate(p[1:]): regs[b+4*i]=int(v,16)
for name,off in [("disp top 0x610000",0x610000),("core ch ctl 0x610200",0x610200),
                 ("core ch push 0x610204",0x610204),("core intr en 0x610028",0x610028),
                 ("head0 control 0x640408",0x640408),("head0 raster 0x640414",0x640414),
                 ("head0 pclk 0x640450",0x640450),("sor2 ctrl 0x640240",0x640240),
                 ("sor2 asy pwr 0x617010",0x617010),("sor2 link ctl 0x61d00c",0x61d00c),
                 ("sor2 lane drive 0x61d118",0x61d118)]:
    print("  %-26s %08x %08x" % (name, off, regs.get(off, 0xdeadbeef)))
PY

echo "--- rebind nouveau $(date -Is) ---"
[ -w "$DEV/enable" ] && echo 0 > "$DEV/enable" 2>/dev/null || true
timeout 60 sh -c "echo $BDF > $DRV/nouveau/bind"
rc=$?; echo "bind rc=$rc"
i=0
while [ $i -lt 20 ] && [ ! -e /dev/dri/card0 ]; do sleep 1; i=$((i+1)); done
echo "driver: $(driver_name)  card0 after ${i}s: $([ -e /dev/dri/card0 ] && echo yes || echo no)"
echo "--- post-rebind dump ---"
dump rebind
echo "--- dmesg since marker ---"
dmesg | sed -n "/$MARK/,\$p"
