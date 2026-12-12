#!/bin/sh
# zj58-watchdog: keep the Thermoking queue's state truthful and recover a
# wedged USB port.
#
# Runs from zj58-watchdog.timer once a minute. It does four things:
#
#   1. Detects whether the ZJ-58 is on the USB bus (device node plus VID:PID,
#      not just /dev/usb/lp0).
#   2. Stops the queue with printer-state-reason "offline-report" while the
#      printer is absent, so AirPrint and macOS show it as stopped/offline
#      instead of a green, idle printer.
#   3. Re-enables the queue on each absent-to-present transition. A queue
#      stopped by a failed write while the printer stays present is left
#      stopped: that needs a human to look at paper or the cable.
#   4. If the printer was present earlier in this boot, has been gone for
#      ZJ58_REBOOT_AFTER seconds while jobs wait, reboots the Pi. A printer
#      power-cycle can wedge the Pi's dwc_otg USB port; a reboot has always
#      restored it and is the only recovery available from software. A
#      printer that is off before boot never causes a reboot, so an
#      intentionally powered-off printer cannot create a reboot loop. A
#      cooldown stamp in /var/lib keeps a flapping printer from rebooting
#      more than once per ZJ58_REBOOT_COOLDOWN.
#
# Metrics are written atomically to the node_exporter textfile directory when
# that directory exists (thermoking is in the nodeexporters group):
#
#   zj58_usb_present 1|0
#   zj58_queue_jobs N
#   zj58_queue_enabled 1|0
#   zj58_usb_wedged 1|0
#   zj58_last_check_timestamp_seconds N
#
# Usage:
#   zj58-watchdog.sh                # one check (what the timer runs)
#   zj58-watchdog.sh --status       # print the state, change nothing
#   zj58-watchdog.sh --dry-run      # say what would change, change nothing
#   zj58-watchdog.sh --help

set -u

QUEUE="${ZJ58_QUEUE:-Thermoking}"
DEVICE="${ZJ58_DEVICE:-/dev/usb/lp0}"
USB_ID="${ZJ58_USB_ID:-0416:aabb}"
STATE_DIR="${ZJ58_STATE_DIR:-/run/zj58-watchdog}"          # tmpfs, per boot
PERSIST_DIR="${ZJ58_PERSIST_DIR:-/var/lib/zj58-watchdog}"  # log and cooldown
TEXTFILE_DIR="${ZJ58_TEXTFILE_DIR:-/var/lib/node_exporter}"
REBOOT_AFTER="${ZJ58_REBOOT_AFTER:-300}"
REBOOT_COOLDOWN="${ZJ58_REBOOT_COOLDOWN:-900}"

STATUS_ONLY=0
DRY_RUN=0

usage() {
    sed -n '1,45p' "$0"
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --status) STATUS_ONLY=1 ;;
        --dry-run) DRY_RUN=1 ;;
        -h|--help) usage; exit 0 ;;
        *) printf 'zj58-watchdog: unknown argument: %s\n' "$1" >&2; usage; exit 2 ;;
    esac
    shift
done

log() { logger -t zj58-watchdog "$@" 2>/dev/null || true; }

persist() {
    [ -d "$PERSIST_DIR" ] || return 0
    LOG_FILE="$PERSIST_DIR/log"
    if [ -f "$LOG_FILE" ] && [ "$(wc -l < "$LOG_FILE" 2>/dev/null || echo 0)" -ge 1500 ]; then
        mv "$LOG_FILE" "$LOG_FILE.1" 2>/dev/null || rm -f "$LOG_FILE"
    fi
    printf '%s %s\n' "$(date -Is)" "$*" >> "$LOG_FILE" 2>/dev/null || true
}

note() { log "$@"; persist "$@"; }

say() { printf '%s\n' "$*"; log "$*"; }

uptime_s() {
    cut -d. -f1 /proc/uptime 2>/dev/null || date +%s
}

usb_present() {
    [ -c "$DEVICE" ] || return 1
    if command -v lsusb >/dev/null 2>&1; then
        lsusb -d "$USB_ID" 2>/dev/null | grep -q . || return 1
    fi
    return 0
}

# The dwc_otg host controller logs "attempt power cycle" when it tries to
# recover a port and fails. Clear the flag when a device enumerates after it,
# so an old wedge earlier in the boot is not mistaken for the current state.
usb_wedged() {
    command -v dmesg >/dev/null 2>&1 || return 1
    dmesg 2>/dev/null | awk '
        /new .*USB device|USB Bidirectional printer/ { wedged = 0 }
        /attempt power cycle|unable to enumerate USB device|device not accepting address/ { wedged = 1 }
        END { exit(wedged ? 0 : 1) }
    '
}

queue_disabled() {
    lpstat -p "$QUEUE" 2>/dev/null | grep -q 'disabled since'
}

queue_offline() {
    queue_reason | grep -q '^offline-report$'
}

queue_reason() {
    lpstat -l -p "$QUEUE" 2>/dev/null | sed -n '2{s/^[[:space:]]*//;p;}'
}

# A queue we may re-enable: either the reason is ours, or CUPS stopped it on a
# failed backend and left the generic message. A named administrative reason
# (cupsdisable -r maintenance) is left alone.
queue_ours() {
    case "$(queue_reason)" in
        offline-report|'Ready to print.'|'') return 0 ;;
        *) return 1 ;;
    esac
}

queue_jobs() {
    lpstat -o "$QUEUE" 2>/dev/null | grep -c . || true
}

write_metrics() {
    [ -d "$TEXTFILE_DIR" ] || return 0
    tmp="$TEXTFILE_DIR/.zj58.$$"
    {
        echo '# HELP zj58_usb_present Whether the ZJ-58 is on the USB bus.'
        echo '# TYPE zj58_usb_present gauge'
        echo "zj58_usb_present $1"
        echo '# HELP zj58_queue_jobs Jobs queued for the Thermoking queue.'
        echo '# TYPE zj58_queue_jobs gauge'
        echo "zj58_queue_jobs $2"
        echo '# HELP zj58_queue_enabled Whether the Thermoking queue is enabled.'
        echo '# TYPE zj58_queue_enabled gauge'
        echo "zj58_queue_enabled $3"
        echo '# HELP zj58_usb_wedged Whether dmesg shows a failed USB port power cycle.'
        echo '# TYPE zj58_usb_wedged gauge'
        echo "zj58_usb_wedged $4"
        echo '# HELP zj58_last_check_timestamp_seconds Unix time of the last watchdog check.'
        echo '# TYPE zj58_last_check_timestamp_seconds gauge'
        echo "zj58_last_check_timestamp_seconds $(date +%s)"
    } > "$tmp" 2>/dev/null && mv "$tmp" "$TEXTFILE_DIR/zj58.prom" 2>/dev/null
    rm -f "$tmp" 2>/dev/null || true
}

present=0
usb_present && present=1
wedged=0
usb_wedged && wedged=1
jobs="$(queue_jobs)"
disabled=0
queue_disabled && disabled=1
enabled=$((1 - disabled))

if [ "$STATUS_ONLY" -eq 1 ]; then
    printf 'usb_present=%s\n' "$present"
    printf 'queue_enabled=%s\n' "$enabled"
    printf 'queue_jobs=%s\n' "$jobs"
    printf 'usb_wedged=%s\n' "$wedged"
    exit 0
fi

mkdir -p "$STATE_DIR" "$PERSIST_DIR" || {
    log "cannot create state directories"
    exit 0
}

# Dry run: say what the real run would do, but leave every marker, the queue,
# the metrics file and the reboot stamp untouched.
if [ "$DRY_RUN" -eq 1 ]; then
    if [ "$present" -eq 1 ]; then
        if [ "$disabled" -eq 1 ]; then
            say "would enable queue $QUEUE: ZJ-58 is on the USB bus"
        else
            say "queue $QUEUE is enabled and ZJ-58 is on the USB bus"
        fi
    else
        if [ "$disabled" -eq 0 ]; then
            say "would stop queue $QUEUE: ZJ-58 is not on the USB bus"
        else
            say "queue $QUEUE is already stopped: ZJ-58 is not on the USB bus"
        fi

        if [ -f "$STATE_DIR/seen-present" ] && [ "$jobs" -gt 0 ] && [ "$REBOOT_AFTER" -gt 0 ]; then
            since="$(cat "$STATE_DIR/absent-since" 2>/dev/null || echo 0)"
            now="$(uptime_s)"
            if [ $((now - since)) -ge "$REBOOT_AFTER" ]; then
                say "would reboot: ZJ-58 absent for $((now - since))s with $jobs job(s) queued (usb_wedged=$wedged)"
            fi
        fi
    fi
    exit 0
fi

if [ "$present" -eq 1 ]; then
    was_offline=0
    [ -f "$STATE_DIR/offline-marked" ] && was_offline=1
    rm -f "$STATE_DIR/absent-since" "$STATE_DIR/offline-marked"

    if [ ! -f "$STATE_DIR/present" ]; then
        note "ZJ-58 is on the USB bus"
        reconciled=1
        if [ "$disabled" -eq 1 ]; then
            if [ "$was_offline" -eq 1 ] || queue_ours; then
                if cupsenable "$QUEUE" >/dev/null 2>&1; then
                    note "queue $QUEUE enabled"
                else
                    note "cupsenable $QUEUE failed"
                    reconciled=0
                fi
            else
                note "queue $QUEUE is disabled for another reason ($(queue_reason)); leaving it stopped"
            fi
        fi
        [ "$reconciled" -eq 1 ] && : > "$STATE_DIR/present"
    fi

    rm -f "$STATE_DIR/foreign-stop"

    # Seen once in this boot. Kept for the reboot decision even after the
    # printer disappears; tmpfs clears it on the next boot.
    : > "$STATE_DIR/seen-present"
else
    if [ -f "$STATE_DIR/present" ]; then
        note "ZJ-58 left the USB bus"
        rm -f "$STATE_DIR/present"
    fi

    if [ ! -f "$STATE_DIR/absent-since" ]; then
        uptime_s > "$STATE_DIR/absent-since"
    fi

    if [ ! -f "$STATE_DIR/offline-marked" ] && [ ! -f "$STATE_DIR/foreign-stop" ]; then
        if [ "$disabled" -eq 0 ]; then
            if cupsdisable -r offline-report "$QUEUE" >/dev/null 2>&1; then
                note "queue $QUEUE stopped: ZJ-58 is not on the USB bus"
                : > "$STATE_DIR/offline-marked"
            else
                note "cupsdisable $QUEUE failed"
            fi
        elif queue_ours; then
            # The backend stop leaves a generic message; make the reason
            # visible to clients even though the queue is already stopped.
            if ! queue_offline; then
                cupsdisable -r offline-report "$QUEUE" >/dev/null 2>&1 ||
                    note "cupsdisable $QUEUE failed"
            fi
            note "queue $QUEUE stopped: ZJ-58 is not on the USB bus"
            : > "$STATE_DIR/offline-marked"
        else
            note "queue $QUEUE is disabled for another reason ($(queue_reason)); leaving it stopped"
            : > "$STATE_DIR/foreign-stop"
        fi
    fi

    if [ -f "$STATE_DIR/seen-present" ] && [ "$jobs" -gt 0 ] && [ "$REBOOT_AFTER" -gt 0 ]; then
        since="$(cat "$STATE_DIR/absent-since" 2>/dev/null || echo 0)"
        now="$(uptime_s)"
        elapsed=$((now - since))
        if [ "$elapsed" -ge "$REBOOT_AFTER" ]; then
            now_epoch="$(date +%s)"
            last_reboot=0
            [ -f "$PERSIST_DIR/reboot-stamp" ] &&
                last_reboot="$(cat "$PERSIST_DIR/reboot-stamp" 2>/dev/null || echo 0)"
            case "$last_reboot" in ''|*[!0-9]*) last_reboot=0 ;; esac

            if [ $((now_epoch - last_reboot)) -ge "$REBOOT_COOLDOWN" ]; then
                note "ZJ-58 absent for ${elapsed}s with $jobs job(s) queued (usb_wedged=$wedged); rebooting to recover the USB port"
                date +%s > "$PERSIST_DIR/reboot-stamp" 2>/dev/null || true
                /sbin/reboot
            fi
        fi
    fi
fi

disabled=0
queue_disabled && disabled=1
enabled=$((1 - disabled))

write_metrics "$present" "$jobs" "$enabled" "$wedged"

exit 0
