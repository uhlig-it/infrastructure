# ZJ-58 USB port wedge and the misleading idle queue — December 2026

Investigated 2026-12-12 on `thermoking`. **Status: resolved in the role.** The printer had fallen off the USB bus; CUPS kept the queue enabled and reported it as idle, so macOS showed a green, available printer while two jobs sat unprinted. The role now reports the real state, exposes metrics, and recovers a wedged port automatically. The underlying `dwc_otg` port wedge is still a host-controller limitation; a powered hub is the prevention.

## Symptom

Two jobs were printed from macOS. The Mac queue was empty, the printer's LED was green and it looked idle, and nothing came out.

## What the host showed

- `lpstat -o Thermoking` listed `Thermoking-55` (16:26) and `Thermoking-56` (16:29).
- `lpstat -p Thermoking` said `printer Thermoking is idle`, `enabled since 16:31:47`.
- `lsusb` showed only the root hub; `/dev/usb/lp0` did not exist.
- The error log showed one failed backend attempt per job, then CUPS' retry backoff:

```text
W [12/Dec/2026:16:26:45 +0100] [Job 55] Backend zj58 returned status 1 (failed)
W [12/Dec/2026:16:29:14 +0100] [Job 56] Backend zj58 returned status 1 (failed)
W [12/Dec/2026:16:31:47 +0100] [Job 55] Backend zj58 returned status 1 (failed)
```

- The kernel had logged the disconnect the night before and never re-enumerated the printer:

```text
Dec 11 23:07:27 usb 1-1: USB disconnect, device number 3
Dec 11 23:07:27 usblp0: removed
Dec 12 16:27:13 usb usb1-port1: attempt power cycle
```

- `page_log` recorded a page for every failed attempt (`total 1`, `total 2`, `total 3`). CUPS accounts for the filter's page output, not for the backend's success, so the page log looked like printing had happened.

## Why macOS showed Available and Idle

`printer-state` is a scheduler property. `idle` means no job is in flight, not that the device is reachable. CUPS only changes it when the backend says so (`STATE:` messages, or exit `4` = `CUPS_BACKEND_STOP`) or when an administrator stops the queue. The old backend checked for the device, printed an error and exited `1`; CUPS recorded a failed job and left the queue enabled and idle. DNS-SD keeps advertising the queue, so AirPrint had no reason to show anything but "idle".

The printer itself cannot help: it implements neither USB printer-class status nor ESC/POS status, so the host cannot ask whether it is out of paper, out of bytes or simply gone. See [`zj58-paper-status-2026-12.md`](zj58-paper-status-2026-12.md).

## Recovery attempts on 2026-12-12

1. `usbreset /dev/bus/usb/001/001` answered `No such device found`.
2. Writing `0` to `/sys/bus/usb/devices/usb1/authorized` deauthorized the root hub, and writing `1` back failed with `can't autoresume for authorization: -22`; the root hub stayed at `authorized=0`.
3. Unbinding and rebinding the `dwc_otg` platform driver oopsed the kernel in `dwc_otg_driver_remove` during probe. The whole USB bus disappeared:

```text
Call trace:
 dwc_otg_driver_remove+0x28/0xa8 (P)
 dwc_otg_driver_probe+0x3a8/0xb48
 ...
```

A reboot was then the only recovery. It brought the printer back as USB device 2. The two jobs had survived in `/var/spool/cups`; `cupsenable Thermoking` plus `lp -i ... -H resume` printed both at 16:40 with no backend errors.

**Do not rebind `dwc_otg` to recover this port.** Reboot instead.

## Fixes in `roles/zj58`

- **Backend state reporting.** The backend now reports the failure on stderr and exits `4` (`CUPS_BACKEND_STOP`) when `/dev/usb/lp0` or USB `0416:aabb` is missing. CUPS stops the queue (`Backend zj58 returned status 4 (stop printer)`), so it no longer sits enabled and idle. CUPS 2.4 logs the backend's `STATE: +offline-report` but does not apply printer-state-reasons from a backend (that channel is documented for filters); the watchdog therefore sets the visible reason itself.
- **Bounded jobs.** The write runs under a 300 s deadline (`ZJ58_JOB_TIMEOUT`). A paper-out or a wedged link that stops accepting bytes no longer blocks the backend forever; the job fails and the queue stops.
- **`zj58-watchdog.timer`.** Runs once a minute, checks the device node plus VID:PID, stops the queue with `cupsdisable -r offline-report` while the printer is absent, and enables it again on the next absent-to-present transition. A queue stopped by a failed write while the printer stays present is left stopped; that needs a human to look at paper or the cable.
- **Metrics.** The watchdog writes `zj58_usb_present`, `zj58_queue_jobs`, `zj58_queue_enabled`, `zj58_usb_wedged` and `zj58_last_check_timestamp_seconds` to the node_exporter textfile directory.
- **Automatic wedge recovery.** If the printer was present earlier in this boot, has been absent for 300 s while jobs wait, the watchdog reboots the Pi. The state directory is tmpfs, so a printer that is off before boot never causes a reboot; a cooldown stamp in `/var/lib` prevents more than one reboot per 900 s. Set `zj58_watchdog_reboot_after: 0` to disable it.

## Follow-up: PSU replacement (2026-12-12 18:14)

A new PSU was fitted and the printer was power-cycled. This time the port did not wedge:

```text
18:14:27 usb 1-1: USB disconnect, device number 2
18:14:27 usblp0: removed
18:15:10 usb 1-1: new full-speed USB device number 3 using dwc_otg
18:15:11 usblp 1-1:1.0: usblp0: USB Bidirectional printer dev 3 ...
```

The host re-enumerated the printer after 43 s with no `attempt power cycle` and no reboot (`zj58_usb_wedged=0`). The watchdog logged `ZJ-58 left the USB bus` at 18:14:47, stopped the queue, then logged `ZJ-58 is on the USB bus` and enabled it at 18:16:11. The queue was stopped for about 84 s, which is the intended truthful state rather than a silent idle queue.

The two original jobs were still in `/var/spool/cups` (`d00055-001`, `d00056-001`, both one-page `etiketten.pdf`). They were resubmitted as `Thermoking-65` and `Thermoking-66` and both completed (page_log at 18:35:10 and 18:35:12) with no backend errors. The new PSU therefore avoided the old wedge; the watchdog handled the expected disconnect/reconnect without human intervention.

## Remaining limitations

- A paper-out, a lid-open or an empty roll still cannot be detected. The timeout makes the hang visible and stops the queue; it does not replace a paper sensor. A GPIO sensor remains the only true fix.
- The `dwc_otg` port wedge is not prevented by software. A powered hub between the Pi and the printer isolates the upstream port from the printer's power cycle and is the recommended hardware fix.
- The automatic reboot is a deliberate trade: one reboot of a dedicated printer appliance instead of a silent queue. It is configurable and only fires while jobs are waiting.

## Verification on 2026-12-12

- Backend discovery prints the direct URI and exits 0.
- Backend with `zj58:/dev/zj58missing` prints `STATE: +offline-report` and exits 4; CUPS logs `Backend zj58 returned status 4 (stop printer)` and stops the queue.
- Backend with a stand-in character device writes the payload and exits 0.
- Watchdog with a wrong USB ID stops the queue (`disabled ... offline-report`) and reports `usb_present=0`, `queue_enabled=0`; with the correct ID it enables it again.
- A temporary queue stopped by the backend with the generic message `Ready to print.` was corrected to `offline-report` by the watchdog, then enabled when the device was present.
- An administrative `cupsdisable -r maintenance` was left stopped across both an absence and a return.
- A real one-page job through the new backend completed in 1 s (`Thermoking-57`).

## Related

- Role and operating notes: [`roles/zj58`](../roles/zj58).
- Operator CUPS cheat sheet: [`docs/zj58-runbook.md`](../docs/zj58-runbook.md).
- Power supply investigation: [`zj58-printing-2026-12.md`](zj58-printing-2026-12.md).
- Paper status investigation: [`zj58-paper-status-2026-12.md`](zj58-paper-status-2026-12.md).
