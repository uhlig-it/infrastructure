# zj58

Installs and configures the Zijiang ZJ-58 thermal printer on a Raspberry Pi as a CUPS queue, shared to the LAN via Avahi/AirPrint and to the tailnet.

Operator cheat sheet: [`docs/zj58-runbook.md`](../../docs/zj58-runbook.md).

The driver is [`klirichek/zj-58`](https://github.com/klirichek/zj-58): `rastertozj` converts CUPS raster to ESC/POS, and `zj58.ppd` describes the printer. Both are built from a pinned commit.

## Do not remove these

They look incidental and are load-bearing.

- **The backend reads `DEVICE_URI` and the spool file argument `$6`.** cupsd invokes a backend as `backend job-id user title copies options [file]`, so `$1` is the job id, not the device URI. Using `$1` writes the job into a file named after the job.
- **`Allow @LOCAL` in `<Location />`.** The packaged `cupsd.conf` allows nothing, so without it every non-localhost client gets `Forbidden` and AirPrint cannot add or print the queue.
- **`Allow 100.64.0.0/10` in `<Location />` while the tailnet listener is configured.** `tailscale0` is a point-to-point `/32` interface, so `@LOCAL` (local subnet) never matches another tailnet node: requests from the tailnet get `403` and `lpstat -h <tailnet-ip>:631` answers "Invalid destination name in list". `zj58_tailscale_cidr` holds the range.
- **Either no `PageLogFormat` line, or one with a value.** The packaged file ships the directive *bare*, which cupsd parses as NULL and then silently disables page accounting. Removing the line entirely is fine — cupsd falls back to its built-in default; the role sets an explicit format instead.
- **CUPS starts after `network-online.target`.** cupsd binds its `Listen` addresses once at startup and gives up on any address that does not exist yet. The stock unit only orders after `network.target`, so a boot can leave cupsd with no LAN listener until it is restarted by hand. The role installs a systemd drop-in for the ordering.
- **The page-size default set by the role.** macOS sends `PageSize` as a millimetre string, which `cups-filters` cannot map back to a PPD choice, so AirPrint jobs fall back to whatever the PPD names as default. `zj58_default_page_size` in `defaults/main.yml` decides the size clients actually get.
- **The backend's exit code and the watchdog's reason.** cupsd derives `printer-state` from the scheduler and what the backend reports, not from the device. The backend exits `4` (`CUPS_BACKEND_STOP`) when the device is gone, so CUPS stops the queue, and `zj58-watchdog.sh` sets the visible `offline-report` reason. Without that, a missing printer leaves the queue enabled and "idle", and AirPrint shows it as available.

## Location

`zj58_location` sets the queue's `printer-location`. cupsd also publishes it as the DNS-SD `note` key, and macOS shows it as the printer's Location; the host's value lives in `inventory/host_vars/thermoking/main.yml`.

With an empty value the queue is advertised as `<printer-info> @ <avahi host name>` — that is how cupsd builds the DNS-SD service name, and the host part is not settable per queue — so clients that display a location fall back to the host name. Set the location instead of renaming the host.

The location is copied into the Mac's local queue when the printer is added. Changing it on the server affects printers added afterwards; an existing queue keeps the location it was created with until it is removed and added again.

## Power supply

The printer draws about 750 mA at 12 V with higher peaks while the head fires. A 300 mA supply is not adequate: it makes jobs stall a few millimetres in, produces `-EPROTO` errors on the USB bus, disconnects the printer, and can wedge the Pi's USB port. Use a supply rated at 3 A or more (3.75 A is in use).

### Running the Pi from the same supply

The Pi Zero 2 W can share the printer's 12 V brick through a 12 V→5 V buck. The current budget is not the constraint: the Pi adds under 0.3 A at 12 V, against roughly 1 A of headroom on the 3.75 A brick. Tap the raw 12 V at the DC input before the printer's switch if it has one, fuse the branch at 1 A, set the buck to 5.15 V under load, and add the input and output bulk capacitors. Feed the Pi through its `PWR IN` micro-USB port, not the GPIO 5 V pins. The risks are the printer's switching transients and a buck that fails short onto the 5 V rail, both cheap to mitigate; the shared brick is a single point of failure that the watchdog already tolerates for an absent printer. Full budget, wiring, mounting notes and test plan: [`investigations/zj58-single-psu-2026-12.md`](../../investigations/zj58-single-psu-2026-12.md).

## Paper status

The printer does not report paper or lid state to the host. The USB printer-class `GET_PORT_STATUS` request stalls, the IEEE-1284 ID is empty, and every ESC/POS status command (`DLE EOT`, `GS r`, `ESC v`, `GS I`, ASB) is silent in both the normal and out-of-paper/lid-open states. Do not add a status query to the backend or expect `media-empty` from CUPS; a job that runs out of paper will block until cancelled. Evidence and options: [`investigations/zj58-paper-status-2026-12.md`](../../investigations/zj58-paper-status-2026-12.md).

## Testing the printer

Never write bytes to the device directly. On 2026-12-10 a hand-built ESC/POS stream sent to `/dev/usb/lp0` made the printer feed blank paper continuously, and only removing its power stopped it: a direct write bypasses cupsd, so there is no job to cancel. The same stream also used one 46 KB raster block, where `rastertozj` emits blocks of 19 rows (912 bytes); nothing larger has been shown to work on this printer.

Print through the queue, with a page bound and a cancel deadline:

```command
$ scp tools/zj58-print-test.sh thermoking.local:/tmp/
$ ssh -t thermoking.local 'sudo sh /tmp/zj58-print-test.sh'          # one page, cancelled after 45 s
$ ssh -t thermoking.local 'sudo sh /tmp/zj58-print-test.sh --stop'   # cancel everything, kill the writer
```

The script refuses to start when the queue is not empty, and cancels the job itself if it outlives its deadline.

## Monitoring and state

The queue's "idle" is not a health signal. `lpstat -p` reports `idle` whenever the scheduler has no job in flight; CUPS derives `printer-state` from the scheduler and the backend, not from the printer. A backend that merely exits `1` leaves the queue enabled, so macOS and AirPrint keep showing a printer that is not on the USB bus as green and available.

The role now makes that state truthful in two places:

- **The backend.** It reports the failure on stderr and exits `4` (`CUPS_BACKEND_STOP`) when `/dev/usb/lp0` or USB device `0416:aabb` is missing, so CUPS stops the queue instead of leaving it idle. A job whose write stops making progress is killed after 300 s (`ZJ58_JOB_TIMEOUT`), so a paper-out or wedged link cannot block a backend forever.
- **`zj58-watchdog.timer`.** Once a minute the watchdog checks the device node and VID:PID. While the printer is absent it stops the queue with `cupsdisable -r offline-report` (or corrects the generic message CUPS leaves after a backend stop); `lpstat -l -p` then shows `disabled ... offline-report`, and clients show it as stopped/offline. When the printer returns it enables the queue again. It re-enables only a queue whose reason is ours, so an administrative stop (`cupsdisable -r maintenance`) is left alone. It also writes metrics for the node_exporter textfile collector:

| metric | meaning |
| --- | --- |
| `zj58_usb_present` | `1` when `/dev/usb/lp0` exists and USB `0416:aabb` is on the bus |
| `zj58_queue_jobs` | jobs waiting on the queue |
| `zj58_queue_enabled` | `1` when the queue is enabled |
| `zj58_usb_wedged` | `1` when dmesg shows a failed port power cycle after the last enumeration |

Useful queries: `zj58_usb_present == 0`, `zj58_usb_wedged == 1`, or `zj58_queue_jobs > 0 and zj58_usb_present == 0`. The metrics file is `/var/lib/node_exporter/zj58.prom`; thermoking is in the `nodeexporters` group, so the collector picks it up when that play is deployed.

Check the state directly without changing anything:

```command
$ ssh thermoking.local 'sudo /usr/local/sbin/zj58-watchdog.sh --status'
usb_present=1
queue_enabled=1
queue_jobs=0
usb_wedged=0
```

A paper-out still cannot be detected: the printer has no status channel, and a job can be written into its buffer without printing. The timeout and queue state make the failure visible; they do not replace a paper sensor.

## Power-cycle recovery

Power-cycling the printer while it is attached can wedge the Pi's `dwc_otg` USB port: the kernel logs `usb usb1-port1: attempt power cycle` and then nothing, and the device never re-enumerates. A reboot of the Pi has always restored it. This is a host-controller failure, not a CUPS failure, so no queue setting can prevent it.

The prevention is a powered hub between the Pi and the printer. It isolates the Pi's upstream port from the printer's power cycle; a hub with per-port power switching can also be cycled from software with `uhubctl`.

The recovery is automatic. `zj58-watchdog.timer` reboots the Pi when all of these hold:

- the printer was present earlier in this boot (a printer that is off before boot never causes a reboot, so an intentionally powered-off printer cannot create a reboot loop);
- it has been absent for `zj58_watchdog_reboot_after` seconds (default 300);
- jobs are waiting on the queue.

`zj58_watchdog_reboot_cooldown` (default 900 s) keeps a flapping printer from rebooting more than once per window. Set `zj58_watchdog_reboot_after: 0` to disable the automatic reboot; the queue still reports offline and is re-enabled when the printer returns. Queued jobs survive a reboot: CUPS keeps them in `/var/spool/cups` and the watchdog enables the queue when the printer is back.

To recover by hand: `ssh thermoking.local 'sudo systemctl reboot'`. Do not try to rebind the `dwc_otg` platform driver instead: it can oops the kernel (`dwc_otg_driver_remove`) and leave the USB bus dead until the reboot.

## Retired workarounds

These were added while chasing symptoms and were later removed; do not reintroduce them without new evidence.

- Pinning `usblp` to the unidirectional alternate setting (`proto_bias=1`). The printer's status channel works fine on an adequate supply; the `/etc/modprobe.d/zj58-usblp.conf` file was removed when that was found, and the role no longer configures `usblp` beyond loading it.
- Chunked, paced or retrying writes in the backend. The printer keeps up at full speed; the backend is a plain copy to `/dev/usb/lp0`.
- Masking `colord`. The D-Bus activation stall it worked around does not reproduce on this host: unmasked and active, a job completed in one second on 2026-12-10. The task was removed from the role.

Background and evidence: [`investigations/zj58-printing-2026-12.md`](../../investigations/zj58-printing-2026-12.md).
