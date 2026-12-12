# ZJ-58 / Thermoking CUPS runbook

Operator cheat sheet for the `Thermoking` queue on `thermoking`. Run commands on the host (`ssh thermoking.local`) unless marked **from the Mac**. Queue control and log commands need `sudo`. The queue is always named `Thermoking`.

Three attributes explain almost everything:

| attribute | meaning |
| --- | --- |
| `printer-state` | `idle` = no job in flight, `processing` = printing, `stopped` = the queue will not print |
| `printer-is-accepting-jobs` | `yes` = new jobs are accepted, `no` = new jobs are rejected |
| `printer-state-message` | the reason shown after `disabled since ...`, e.g. `offline-report` or `maintenance` |

`idle` is not a health signal: it only means the scheduler has no active job. The printer can be gone and the queue still look idle until the watchdog stops it.

## Where these run

All ten commands are written for the Raspi (Raspberry Pi OS, CUPS 2.4) and were verified there. The CUPS client commands (`lpstat`, `lp`, `cancel`, `cupsdisable`, `cupsenable`, `cupsreject`, `cupsaccept`) also exist on macOS, but they act on the Mac's local queue unless you pass `-h thermoking.local`; remote queue-control is subject to the server's CUPS admin policy and is not the supported path. Run queue control on the Raspi with `sudo`. The USB, systemd, log and watchdog commands are Raspi-only; the Mac-side equivalents are in "From the Mac".

## The 10 commands

### 1. Health at a glance

```sh
lpstat -t
```

Shows the scheduler, the device URI, whether the queue is accepting, whether it is enabled, and any queued jobs. Start here.

### 2. Why is the printer stopped?

```sh
lpstat -l -p Thermoking
```

The line after the date is the reason. `offline-report` means the printer is off the USB bus; `maintenance` (or another name) means someone stopped it deliberately. Also look at `Alerts:`.

### 3. What is waiting?

```sh
lpstat -o Thermoking
```

Lists queued and active jobs. `lpq -P Thermoking` is the older equivalent.

### 4. Print a file

```sh
lp -d Thermoking -t "labels" file.pdf
lp -d Thermoking -n 2 file.pdf
```

`-t` sets the job title, `-n` the number of copies. From the Mac, `lp -d Thermoking file.pdf` uses the local AirPrint queue; `lp -h thermoking.local -d Thermoking file.pdf` talks to the server directly.

### 5. Cancel jobs

```sh
cancel Thermoking-123
cancel -a Thermoking
```

The first cancels one job; the second cancels every job on this queue, including the active one. Avoid bare `cancel -a`, which cancels jobs on every queue on the host.

### 6. Stop and resume processing

```sh
sudo cupsdisable -r "maintenance" Thermoking
sudo cupsenable Thermoking
```

`cupsdisable` stops the queue from processing; queued jobs stay and print when it is enabled again. Always give a reason with `-r` so the state is visible. `cupsenable` clears both the stop and the reason.

### 7. Stop and resume accepting new jobs

```sh
sudo cupsreject -r "maintenance" Thermoking
sudo cupsaccept Thermoking
```

`cupsreject` stops new jobs from entering the queue but lets the current job finish. Use this when you want to drain the queue before taking the printer away; use `cupsdisable` when you want the current job to stop too.

### 8. Read the error log

```sh
sudo tail -n 50 /var/log/cups/error_log
sudo tail -f /var/log/cups/error_log
```

Look for `Backend zj58 returned status ...` and `zj58: ...` lines. A missing device produces `status 4 (stop printer)` and a clear `zj58:` message.

### 9. Is the printer on the USB bus?

```sh
lsusb -d 0416:aabb
ls -l /dev/usb/lp0
sudo dmesg | tail -n 20
```

Both the USB device and the character device must exist. `dmesg` shows the disconnect and re-enumeration history; `attempt power cycle` without a following `new full-speed USB device` is the wedged-port signature.

### 10. Ask the watchdog

```sh
sudo /usr/local/sbin/zj58-watchdog.sh --status
sudo /usr/local/sbin/zj58-watchdog.sh --dry-run
sudo tail -n 20 /var/lib/zj58-watchdog/log
systemctl status zj58-watchdog.timer
```

`--status` prints `usb_present`, `queue_enabled`, `queue_jobs` and `usb_wedged` without changing anything. `--dry-run` says what the watchdog would do. The log records every stop, enable and reboot decision.

## Common situations

### The queue looks idle but nothing comes out

Run `lpstat -t`, `lsusb -d 0416:aabb`, `ls -l /dev/usb/lp0`, and the watchdog `--status`. If the jobs drained and the printer is present, the printer accepted the data; the problem is in the printer, not CUPS. Power-cycle the printer. With the new PSU the host should re-enumerate it; the watchdog stops the queue while it is gone and enables it when it returns.

### I need to take the printer out of service

```sh
sudo cupsdisable -r "maintenance" Thermoking
```

The watchdog will not override a named reason. Put it back with `sudo cupsenable Thermoking`.

### A job is stuck

```sh
lpstat -o Thermoking
cancel -a Thermoking
```

If a backend is still holding the device, use the bounded tool rather than writing to `/dev/usb/lp0`:

```sh
sudo sh /tmp/zj58-print-test.sh --stop
```

That cancels the queue and kills the writer. It cannot clear the printer's own buffer; if the printer is still feeding, remove its power.

### Reprint a completed job

CUPS keeps the original data and control file in `/var/spool/cups` while the job is preserved:

```sh
sudo ls -l /var/spool/cups
sudo cp /var/spool/cups/d00055-001 /tmp/reprint.pdf
sudo chown "$USER" /tmp/reprint.pdf
lp -d Thermoking -t "reprint" /tmp/reprint.pdf
```

The `dXXXXX-001` file is the original data; `cXXXXX` holds the attributes and original job name. If the data file is gone, resubmit from the source.

### Bounded test print

```sh
scp tools/zj58-print-test.sh thermoking.local:/tmp/
ssh -t thermoking.local 'sudo sh /tmp/zj58-print-test.sh'
```

It prints one page through the queue and cancels itself after 45 seconds. Use `--pages 2` or `--deadline 90` if needed. Never write bytes directly to `/dev/usb/lp0`.

### Power-cycle the printer

No host command is needed. The watchdog notices the disconnect, stops the queue with `offline-report`, and enables it again when the printer re-enumerates. If a genuine wedge persists while jobs wait, it reboots the Pi once after 5 minutes. Manual reboot: `ssh thermoking.local 'sudo systemctl reboot'`.

### From the Mac

```sh
lpstat -h thermoking.local -l -p Thermoking
lp -h thermoking.local -d Thermoking file.pdf
```

The local AirPrint queue (`lp -d Thermoking ...`) is usually enough; the `-h` form bypasses it and queries the server directly.

## Extras

```sh
sudo tail -n 20 /var/log/cups/page_log        # pages the filter produced, not physical pages
cat /var/lib/node_exporter/zj58.prom          # watchdog metrics
sudo systemctl restart cups                    # only if cupsd itself is wedged
```

`page_log` counts the filter's output. A jammed or out-of-paper job can still appear there; it is not proof that paper moved.

## Do not

- Do not write directly to `/dev/usb/lp0`. A direct write has no CUPS job to cancel and has put the printer into continuous feed before.
- Do not rebind the `dwc_otg` platform driver to recover a wedged port; it can oops the kernel. Reboot instead.
- Do not remove and recreate the queue to clear a state. Use `cupsenable`/`cupsaccept` and the logs.
- Do not expect `media-empty`. The printer exposes no paper or lid status; a jam is only visible at the printer.

## Related

- Role and design notes: [`roles/zj58/README.md`](../roles/zj58/README.md).
- USB wedge and queue-state investigation: [`investigations/zj58-usb-wedge-2026-12.md`](../investigations/zj58-usb-wedge-2026-12.md).
- Paper-status investigation: [`investigations/zj58-paper-status-2026-12.md`](../investigations/zj58-paper-status-2026-12.md).
- Sharing the printer's 12 V supply with the Pi: [`investigations/zj58-single-psu-2026-12.md`](../investigations/zj58-single-psu-2026-12.md).
