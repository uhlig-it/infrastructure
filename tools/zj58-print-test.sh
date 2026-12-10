#!/bin/sh
# Bounded print test for the Thermoking (ZJ-58) CUPS queue.
#
# Why this exists: on 2026-12-10 a test that wrote a hand-built ESC/POS
# stream straight to /dev/usb/lp0 put the printer into an undefined state.
# It fed blank paper continuously, and only removing power stopped it, for
# two reasons. A direct write bypasses cupsd, so there was no job to
# cancel; and the stream used one 46 KB raster block where the driver uses
# blocks of 19 rows (912 bytes). Nothing larger has ever been shown to work
# on this printer.
#
# What this enforces:
#   * every page goes through a CUPS job, so `cancel -a` always works;
#   * the job is cancelled automatically if it outlives its deadline;
#   * nothing is written to the device directly, ever.
#
# Usage, with the script copied to the host:
#   scp tools/zj58-print-test.sh thermoking.local:/tmp/
#   ssh -t thermoking.local 'sudo sh /tmp/zj58-print-test.sh'
#   ssh -t thermoking.local 'sudo sh /tmp/zj58-print-test.sh --pages 2'
#   ssh -t thermoking.local 'sudo sh /tmp/zj58-print-test.sh --stop'
#
# The payload is the role's /tmp/zj58-testpage.txt: three short lines.

set -eu

QUEUE=Thermoking
TEXT=/tmp/zj58-testpage.txt
PAGES=1
DEADLINE=45
ASSUME_YES=0

log() { printf 'zj58-print-test: %s\n' "$*" >&2; }

usage() {
    sed -n '2,25p' "$0"
}

while [ $# -gt 0 ]; do
    case "$1" in
        --stop)
            log "cancelling every job on $QUEUE"
            cancel -a "$QUEUE" 2>&1 || true
            log "killing any writer that holds the printer device"
            fuser -k /dev/usb/lp0 2>&1 || log "no process held the device"
            log "the printer's own buffer cannot be recalled from the host"
            log "if it is still feeding, remove its power"
            exit 0
            ;;
        --pages)
            [ $# -ge 2 ] || { usage; exit 2; }
            PAGES=$2
            shift
            ;;
        --deadline)
            [ $# -ge 2 ] || { usage; exit 2; }
            DEADLINE=$2
            shift
            ;;
        --yes)
            ASSUME_YES=1
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            log "unknown argument: $1"
            usage
            exit 2
            ;;
    esac
    shift
done

[ "$(id -u)" -eq 0 ] || { log "run as root"; exit 1; }
[ -r "$TEXT" ] || { log "$TEXT is missing; the zj58 role creates it"; exit 1; }
[ -c /dev/usb/lp0 ] || { log "/dev/usb/lp0 is not a character device"; exit 1; }
lsusb | grep -q '0416:aabb' || { log "the printer is not on the USB bus"; exit 1; }

if lpstat -o "$QUEUE" 2>/dev/null | grep -q .; then
    log "the queue is not empty; refusing to start (run --stop first)"
    exit 1
fi
lpstat -p "$QUEUE" 2>/dev/null | grep -q 'is idle' || {
    log "the printer is not idle"
    exit 1
}

if [ "$ASSUME_YES" -eq 0 ]; then
    if [ -t 0 ]; then
        printf 'About to print %s page(s) on %s. Type YES to continue: ' "$PAGES" "$QUEUE" >&2
        read -r answer || answer=""
        [ "$answer" = YES ] || { log "aborted"; exit 1; }
    else
        log "not a terminal; pass --yes to confirm $PAGES page(s) on $QUEUE"
        exit 1
    fi
fi

log "submitting $PAGES page(s) from $TEXT"
lp -d "$QUEUE" -n "$PAGES" "$TEXT" || { log "lp failed"; exit 1; }

start=$(date +%s)
now=$start
while lpstat -o "$QUEUE" 2>/dev/null | grep -q .; do
    now=$(date +%s)
    if [ "$((now - start))" -ge "$DEADLINE" ]; then
        log "job still queued after ${DEADLINE}s; cancelling"
        cancel -a "$QUEUE" 2>&1 || true
        exit 1
    fi
    sleep 1
done

log "completed in $((now - start))s"
lpstat -p "$QUEUE"
